# /// script
# requires-python = ">=3.12"
# dependencies = ["playwright>=1.50", "pillow>=11"]
# ///
"""Record the README demo GIF (SW-111).

    uv run scripts/record_demo.py                # writes docs/demo.gif

Starts the backend (replay of the synthetic sample) and the Vite dev server, drives
the radar display in the locally installed Google Chrome, then assembles the frames.
Needs `uv`, `npm install` done in web/, Chrome, and network access for the map tiles.

Scenario: an alert appears (MTCD), it becomes STCA, then the same instant is replayed
with the constant velocity predictor to compare the number of alerts.
"""

# ruff: noqa: RUF001  (the replay speed buttons of the UI use the multiplication sign)
from __future__ import annotations

import argparse
import io
import json
import os
import signal
import subprocess
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from PIL import Image
from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
BACKEND_PORT, WEB_PORT = 8765, 5199
WEB = f"http://localhost:{WEB_PORT}"

# Offsets (simulated seconds from the start of data/sample/synthetic.parquet).
PAIR = {"471786", "49b1c0"}  # injected conflict, see data/sample/truth.json
T_BEFORE = 4490  # just before the alert shows up
WARMUP_S = 240  # history needed to rebuild tracks, trails and alert states

VIEWPORT = {"width": 1280, "height": 720}
GIF_WIDTH = 960
FRAME_S = 0.12


def get(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.load(r)


def post(path: str, body: dict) -> None:
    req = urllib.request.Request(
        f"http://127.0.0.1:{BACKEND_PORT}{path}",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    urllib.request.urlopen(req, timeout=5).close()


def control(action: str, value: float | None = None) -> None:
    post("/api/replay/control", {"action": action, "value": value})


def wait_http(url: str, timeout_s: float = 60) -> None:
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            urllib.request.urlopen(url, timeout=2).close()
            return
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.5)


@contextmanager
def servers() -> Iterator[None]:
    env = os.environ | {
        "SEPWATCH_PREDICTOR": "gbm",
        "SEPWATCH_CONFLICT_PROBABILITY_THRESHOLD": "0.5",
        "SEPWATCH_BACKEND": f"http://127.0.0.1:{BACKEND_PORT}",
    }
    commands = [
        (
            ["uv", "run", "--extra", "ml", "sepwatch", "serve",
             "--replay", "data/sample", "--port", str(BACKEND_PORT)],
            ROOT / "backend",
        ),
        (["npm", "run", "dev", "--", "--port", str(WEB_PORT), "--strictPort"], ROOT / "web"),
    ]  # fmt: skip
    procs: list[subprocess.Popen[bytes]] = []
    try:
        for cmd, cwd in commands:
            # own process group: `uv` and `npm` spawn children that must stop too
            procs.append(
                subprocess.Popen(
                    cmd, cwd=cwd, env=env, stdout=subprocess.DEVNULL, start_new_session=True
                )
            )
        wait_http(f"http://127.0.0.1:{BACKEND_PORT}/health")
        wait_http(WEB)
        yield
    finally:
        for p in procs:
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGTERM)
        for p in procs:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                # uvicorn waits forever on a WebSocket while the replay is paused
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()


class Recorder:
    """Screenshots with their on-screen duration. Time between two calls is cut out."""

    def __init__(self, page: Page) -> None:
        self.page = page
        self.frames: list[tuple[Image.Image, int]] = []

    def shoot(self, duration_ms: int) -> None:
        png = self.page.screenshot(type="png")
        img = Image.open(io.BytesIO(png)).convert("RGB")
        height = round(img.height * GIF_WIDTH / img.width)
        img = img.resize((GIF_WIDTH, height), Image.Resampling.LANCZOS)
        self.frames.append((img, duration_ms))

    def film(self, seconds: float, until: str | None = None, playback: float = 1.0) -> None:
        """Film for `seconds` or until the JS expression `until` is true.

        `playback` below 1 shows the segment faster than it happened.
        """
        end = time.monotonic() + seconds
        last = time.monotonic()
        while time.monotonic() < end:
            self.page.wait_for_timeout(FRAME_S * 1000)
            now = time.monotonic()
            self.shoot(round((now - last) * 1000 * playback))
            last = now
            if until and self.page.evaluate(until):
                return
        if until:
            raise RuntimeError(f"never happened while filming: {until}")

    def save(self, out: Path) -> None:
        # one shared palette, no dithering: unchanged pixels stay identical between frames
        picks = [self.frames[i][0] for i in range(0, len(self.frames), len(self.frames) // 8)]
        sheet = Image.new("RGB", (GIF_WIDTH, sum(p.height for p in picks)))
        for i, p in enumerate(picks):
            sheet.paste(p, (0, i * p.height))
        palette = sheet.quantize(colors=128, method=Image.Quantize.MEDIANCUT)
        images = [f.quantize(palette=palette, dither=Image.Dither.NONE) for f, _ in self.frames]
        images[0].save(
            out,
            save_all=True,
            append_images=images[1:],
            duration=[d for _, d in self.frames],
            loop=0,
            optimize=True,
        )


def caption(page: Page, text: str) -> None:
    page.evaluate(
        """text => {
          let el = document.getElementById('demo-caption')
          if (!el) {
            el = document.createElement('div')
            el.id = 'demo-caption'
            el.style.cssText = 'position:fixed;left:16px;top:64px;z-index:99;padding:10px 16px;' +
              'font:600 20px ui-monospace,Menlo,monospace;color:#fff;background:#0b1418e6;' +
              'border:1px solid #3ddc97;border-radius:6px;pointer-events:none'
            document.body.appendChild(el)
          }
          el.textContent = text
        }""",
        text,
    )


CLOCK_JS = "document.querySelector('.topbar .clock')?.textContent"
STCA_JS = "document.querySelector('.alert.selected.stca') !== null"


def clock(t: float) -> str:
    return time.strftime("%H:%M:%SZ", time.gmtime(t))


def alert_count(page: Page) -> int:
    return int(page.inner_text(".alerts h2 .count"))


def replay_until(page: Page, predictor: str, t: float, speed: float = 60) -> None:
    """Off camera: rebuild the state from scratch and pause exactly on the cycle at `t`."""
    # jumping to the end first forces the pipeline to reset on the jump back
    control("speed", 10)
    control("seek", get(f"http://127.0.0.1:{BACKEND_PORT}/api/replay")["end"])
    control("play")
    page.wait_for_timeout(2500)
    post("/api/predictor", {"name": predictor})
    control("speed", speed)
    control("seek", t - WARMUP_S)
    # one more cycle is delivered after `pause`, hence the 10 s margin
    page.wait_for_function(f"{CLOCK_JS} === '{clock(t - 40)}'", polling=20)
    control("speed", 10)
    page.wait_for_function(f"{CLOCK_JS} === '{clock(t - 10)}'", polling=20)
    control("pause")
    page.wait_for_function(f"{CLOCK_JS} === '{clock(t)}'", polling=20)


def scenario(page: Page, rec: Recorder) -> None:
    t0 = get(f"http://127.0.0.1:{BACKEND_PORT}/api/replay")["start"]

    # 1. traffic, then a new alert
    replay_until(page, "gbm", t0 + T_BEFORE)
    page.goto(WEB)
    page.wait_for_selector(".alerts h2 .count")
    page.wait_for_timeout(4000)  # map tiles
    caption(page, "Trafic suisse rejoué (données synthétiques)")
    page.click(".speeds button:text-is('×10')")
    page.click(".replay .play")
    before = alert_count(page)
    rec.film(8, until=f"+document.querySelector('.alerts h2 .count').textContent > {before}")
    caption(page, "Nouvelle alerte : conflit prévu dans 8 min (MTCD)")
    rec.film(0.5)

    # 2. zoom on the pair and fast forward until it becomes short term
    active = get(f"http://127.0.0.1:{BACKEND_PORT}/api/alerts")["active"]
    alert = next(a for a in active if {a["a"], a["b"]} == PAIR)
    page.click(f".alerts li:has-text('{alert['cs_a']}'):has-text('{alert['cs_b']}')")
    rec.film(2.0)
    caption(page, "Avance rapide")
    page.click(".speeds button:text-is('×60')")
    rec.film(15, until=STCA_JS, playback=0.6)
    page.click(".speeds button:text-is('×10')")
    caption(page, "Moins de 2 min : l'alerte passe en STCA")
    rec.film(2.0)

    # 3. same instant, both predictors, whole airspace
    t_cmp = t0 + 4920
    for predictor, label in (
        ("gbm", "LightGBM + P(conflit) ≥ 0,5"),
        ("cv", "Vitesse constante (CV)"),
    ):
        replay_until(page, predictor, t_cmp)
        page.goto(WEB)
        page.wait_for_selector(".alerts h2 .count")
        page.wait_for_timeout(4000)
        caption(page, f"Même instant · {label} : {alert_count(page)} alertes")
        rec.film(2.8)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=ROOT / "docs" / "demo.gif")
    args = ap.parse_args()

    with servers(), sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(viewport=VIEWPORT)
        page.goto(WEB)
        rec = Recorder(page)
        scenario(page, rec)
        browser.close()

    rec.save(args.out)
    seconds = sum(d for _, d in rec.frames) / 1000
    size_mb = args.out.stat().st_size / 1e6
    print(f"{args.out}: {len(rec.frames)} frames, {seconds:.1f} s, {size_mb:.1f} MB")


if __name__ == "__main__":
    main()
