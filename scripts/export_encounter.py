"""Refresh the embedded encounter in docs/demo.html from the bundled replay."""

import json
from pathlib import Path

from sepwatch.config import Settings
from sepwatch.geo.projection import wgs84_to_lv95
from sepwatch.geo.units import M_PER_NM
from sepwatch.ingest.replay import ReplaySource
from sepwatch.pipeline import Pipeline

ROOT = Path(__file__).resolve().parents[1]
PAIR = ("315a33", "405581")
X, Y = wgs84_to_lv95(47.104, 8.719)


def point(lon: float, lat: float) -> list[float]:
    x, y = wgs84_to_lv95(lat, lon)
    return [round(float(x - X) / M_PER_NM, 3), round(float(Y - y) / M_PER_NM, 3)]


def export() -> list[dict]:
    source = ReplaySource.from_path(ROOT / "backend/data/sample")
    settings = Settings(
        _env_file=None,
        predictor="gbm",
        model_dir=ROOT / "models",
        conflict_probability_threshold=None,
        database_url=None,
    )
    pipeline = Pipeline(settings, source)
    assert pipeline.predictor.name == "gbm"
    frames = []
    for batch in source.batches:
        snap = pipeline.step(batch)
        alert = next((a for a in snap["alerts"] if {a["a"], a["b"]} == set(PAIR)), None)
        if not alert or alert["last_seen"] != batch.t:
            if frames:
                break
            continue
        tracks = {t["id"]: t for t in snap["tracks"]}
        planes = []
        for key in PAIR:
            t = tracks[key]
            planes.append(
                {
                    "name": t["cs"],
                    "pos": point(t["lon"], t["lat"]),
                    "heading": t["hdg"],
                    "future": [point(*xy) for xy in t["lead"][:2]],
                }
            )
        frames.append(
            {
                "time": int(batch.t),
                "planes": planes,
                "level": alert["level"],
                "horizontal": alert["d_h_now_nm"],
                "vertical": alert["d_v_now_ft"],
                "lead": round(alert["t_los"]),
            }
        )
    assert {f["level"] for f in frames} == {"mtcd", "stca"}
    assert min(f["horizontal"] for f in frames) < 5
    return frames


if __name__ == "__main__":
    page = ROOT / "docs/demo.html"
    start, end = '<script id="data" type="application/json">', "</script>"
    before, rest = page.read_text().split(start)
    after = rest.split(end, 1)[1]
    payload = json.dumps(export(), separators=(",", ":"), allow_nan=False)
    data = payload.replace("<", r"\u003c")
    page.write_text(before + start + data + end + after)
