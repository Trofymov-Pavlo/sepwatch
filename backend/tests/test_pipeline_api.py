"""End-to-end: synthetic traffic with injected conflicts through the whole pipeline
(SW-060, SW-081) and API endpoints (SW-064, SW-065)."""

import asyncio
import json
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sepwatch.api.app import create_app
from sepwatch.config import Settings
from sepwatch.geo.projection import wgs84_to_lv95
from sepwatch.geo.reference import APT_XY
from sepwatch.ingest.replay import ReplaySource
from sepwatch.pipeline import Pipeline
from sepwatch.sim.traffic import generate
from sepwatch.storage.parquet import frame_to_batches, read_dir


@pytest.fixture(scope="module")
def sim(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("sim")
    generate(out, hours=1.0, seed=7, n_conflicts=6)
    return out


def run_all(sim: Path, predictor: str = "ctrv", **overrides: Any) -> Pipeline:
    settings = Settings(predictor=predictor, **overrides)
    src = ReplaySource(frame_to_batches(read_dir(sim / "synthetic.parquet")), speed=0)
    p = Pipeline(settings, src)
    for b in src.batches:
        p.step(b)
    # flush remaining alerts
    p.alerts.update([], src.end_t + 600)
    p.alerts.update([], src.end_t + 1200)
    for al in p.alerts.drain_closed():
        p._close(al)
    for al in list(p.alerts.alerts.values()):
        p._close(al)
    return p


def test_injected_conflicts_are_detected(sim: Path) -> None:
    truth = json.loads((sim / "truth.json").read_text())["injected"]
    p = run_all(sim)
    alerted = {(a["a"], a["b"]) for a in p.history}
    for t in truth:
        key = tuple(sorted((t["a"], t["b"])))
        if t["is_conflict"]:
            assert key in alerted, f"missed injected conflict {t}"
    # every true conflict got an STCA before the crossing
    stca = {(a["a"], a["b"]) for a in p.history if a["max_level"] == "stca"}
    for t in truth:
        if t["is_conflict"]:
            assert tuple(sorted((t["a"], t["b"]))) in stca


def test_vertical_near_miss_not_alerted(sim: Path) -> None:
    truth = json.loads((sim / "truth.json").read_text())["injected"]
    p = run_all(sim)
    alerted = {(a["a"], a["b"]) for a in p.history}
    for t in truth:
        if t["vertical_ft"] == 2000:
            assert tuple(sorted((t["a"], t["b"]))) not in alerted


def swiss_zone_file(tmp_path: Path, sep_h_nm: float) -> Path:
    # larger than the traffic area: a predicted CPA can be 10 minutes of flight outside it
    ring = [[0.0, 40.0], [20.0, 40.0], [20.0, 55.0], [0.0, 55.0], [0.0, 40.0]]
    feature = {
        "type": "Feature",
        "properties": {"name": "everything", "sep_h_nm": sep_h_nm},
        "geometry": {"type": "Polygon", "coordinates": [ring]},
    }
    path = tmp_path / "zones.geojson"
    path.write_text(json.dumps({"type": "FeatureCollection", "features": [feature]}))
    return path


def test_zones_lower_the_minimum_of_alerts_and_of_the_ground_truth(
    sim: Path, tmp_path: Path
) -> None:
    """SW-056: with a 3 NM minimum everywhere, alerts are a subset, and a pass between 3 and
    5 NM is no longer a true conflict."""
    base = run_all(sim)
    zoned = run_all(sim, zones_path=swiss_zone_file(tmp_path, 3.0))
    pairs = {(a["a"], a["b"]) for a in base.history}
    zoned_pairs = {(a["a"], a["b"]) for a in zoned.history}
    assert zoned_pairs < pairs
    assert all(a["sep_h_nm"] == 3.0 for a in zoned.history)
    assert all(a["sep_h_nm"] == 5.0 for a in base.history)
    for a in zoned.history:
        if a["outcome"] == "true_conflict":
            assert a["observed_min_h_nm"] < 3.0


def test_reference_endpoint(sim: Path) -> None:
    src = ReplaySource(frame_to_batches(read_dir(sim / "synthetic.parquet")), speed=0)
    with TestClient(create_app(Settings(), source=src, autostart=False)) as client:
        body = client.get("/api/reference").json()
    assert body["type"] == "FeatureCollection"
    points = {}
    borders = []
    for feature in body["features"]:
        geometry = feature["geometry"]
        if geometry["type"] == "Point":
            lon, lat = geometry["coordinates"]
            assert 5 < lon < 11 and 45 < lat < 48
            code = feature["properties"]["icao"]
            assert code not in points
            points[code] = (lat, lon)
        else:
            assert geometry["type"] == "Polygon"
            borders.append(geometry["coordinates"][0])
    assert set(points) == {"LSZH", "LSGG", "LFSB", "LSZB", "LSZA", "LSGS"}
    assert len(borders) == 1 and borders[0][0] == borders[0][-1]
    assert list(APT_XY) == ["LSZH", "LSGG"]
    assert APT_XY["LSZH"] == (*wgs84_to_lv95(47.4647, 8.5492), 432)
    assert APT_XY["LSGG"] == (*wgs84_to_lv95(46.2381, 6.109), 411)


def test_zones_endpoint(sim: Path, tmp_path: Path) -> None:
    src = ReplaySource(frame_to_batches(read_dir(sim / "synthetic.parquet")), speed=0)
    with TestClient(create_app(Settings(), source=src, autostart=False)) as client:
        assert client.get("/api/zones").json() == {"default_sep_h_nm": 5.0, "zones": []}
    settings = Settings(zones_path=swiss_zone_file(tmp_path, 3.0))
    with TestClient(create_app(settings, source=src, autostart=False)) as client:
        body = client.get("/api/zones").json()
        assert body["default_sep_h_nm"] == 5.0
        assert [(z["name"], z["sep_h_nm"]) for z in body["zones"]] == [("everything", 3.0)]
        assert body["zones"][0]["polygon"][0] == [0.0, 40.0]


def test_replay_is_deterministic(sim: Path) -> None:
    a = [(x["a"], x["b"], x["first_seen"]) for x in run_all(sim).history]
    b = [(x["a"], x["b"], x["first_seen"]) for x in run_all(sim).history]
    assert a == b


def test_cycle_latency_and_payload(sim: Path) -> None:
    settings = Settings(predictor="ctrv")
    src = ReplaySource(frame_to_batches(read_dir(sim / "synthetic.parquet")), speed=0)
    p = Pipeline(settings, src)
    snaps = [p.step(b) for b in src.batches[:60]]
    last = snaps[-1]
    assert last["schema_version"] == 1
    assert len(last["tracks"]) > 50
    assert last["stats"]["timings_ms"]["total"] < 1000
    assert len(json.dumps(last)) < 200_000
    tr = last["tracks"][0]
    assert {"id", "cs", "lat", "lon", "fl", "gs", "hdg", "vr", "trail", "lead"} <= tr.keys()


def test_api_endpoints(sim: Path) -> None:
    settings = Settings(replay_path=sim, replay_speed=0, predictor="ctrv")
    src = ReplaySource(frame_to_batches(read_dir(sim / "synthetic.parquet")), speed=0)
    app = create_app(settings, source=src, autostart=False)
    with TestClient(app) as client:
        p: Pipeline = app.state.pipeline
        for b in src.batches[:30]:
            p.step(b)
        assert client.get("/health").json()["status"] == "ok"
        assert client.get("/api/stats").json()["tracks"] > 0
        assert "active" in client.get("/api/alerts").json()
        series = client.get("/api/stats/history").json()
        assert series["tracks"] and series["alerts"]
        info = client.get("/api/replay").json()
        assert info["start"] < info["end"]
        r = client.post("/api/replay/control", json={"action": "speed", "value": 30})
        assert r.json()["speed"] == 30
        assert client.post("/api/replay/control", json={"action": "pause"}).json()["paused"]
        assert (
            client.post("/api/replay/control", json={"action": "speed", "value": -1}).status_code
            == 422
        )
        assert client.get("/api/predictor").json()["active"] == "ctrv"
        assert client.post("/api/predictor", json={"name": "cv"}).json()["active"] == "cv"
        assert client.post("/api/predictor", json={"name": "zzz"}).status_code == 422
        icao = p.last_snapshot["tracks"][0]["id"]  # type: ignore[index]
        assert len(client.get(f"/api/tracks/{icao}/history").json()["points"]) > 0
        assert client.get("/api/tracks/nope/history").status_code == 404
        assert client.post("/api/alerts/99999/ack").status_code == 404
        with client.websocket_connect("/ws/traffic") as ws:
            snap = ws.receive_json()
            assert snap["schema_version"] == 1


def test_prediction_overlay_endpoint(sim: Path) -> None:
    settings = Settings(replay_path=sim, replay_speed=0, predictor="ctrv")
    src = ReplaySource(frame_to_batches(read_dir(sim / "synthetic.parquet")), speed=0)
    app = create_app(settings, source=src, autostart=False)
    with TestClient(app) as client:
        p: Pipeline = app.state.pipeline
        for b in src.batches[:40]:
            p.step(b)
        tr = p.last_snapshot["tracks"][0]  # type: ignore[index]
        url = f"/api/tracks/{tr['id']}/predictions"
        r = client.get(url, params={"names": ["cv", "ctrv"]})
        assert r.status_code == 200
        body = r.json()
        assert body["horizons"][0] == 0.0 and body["horizons"][-1] == 600.0
        assert set(body["paths"]) == {"cv", "ctrv"}
        for path in body["paths"].values():
            assert len(path) == len(body["horizons"])
            # the first point is the aircraft itself, whatever the predictor
            assert path[0][:2] == pytest.approx([tr["lon"], tr["lat"]], abs=2e-4)
        # the predictors really differ, on an aircraft that is turning
        gaps = []
        for other in p.last_snapshot["tracks"]:  # type: ignore[index]
            both = client.get(
                f"/api/tracks/{other['id']}/predictions", params={"names": ["cv", "ctrv"]}
            ).json()["paths"]
            gaps.append(
                max(
                    abs(a - b)
                    for a, b in zip(both["cv"][-1][:2], both["ctrv"][-1][:2], strict=True)
                )
            )
        assert max(gaps) > 0.01  # degrees, about 1 km
        assert client.get("/api/tracks/nope/predictions", params={"names": "cv"}).status_code == 404
        assert client.get(url, params={"names": "zzz"}).status_code == 422
        assert client.get(url).status_code == 422


@pytest.mark.parametrize("cancel", [False, True])
async def test_idle_socket_cleanup_without_tcp(sim: Path, cancel: bool) -> None:
    """Drive ASGI directly so closing a test client cannot mask leaked subscribers."""
    src = ReplaySource.from_path(sim, speed=0)
    app = create_app(Settings(predictor="cv"), source=src, autostart=False)
    incoming: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    outgoing: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    scope = {
        "type": "websocket",
        "path": "/ws/traffic",
        "scheme": "ws",
        "headers": [],
        "query_string": b"",
        "root_path": "",
    }
    async with app.router.lifespan_context(app):
        pipe: Pipeline = app.state.pipeline
        pipe.step(src.batches[0])
        initial = asyncio.all_tasks()
        task = asyncio.create_task(app(scope, incoming.get, outgoing.put))
        async with asyncio.timeout(3):
            await incoming.put({"type": "websocket.connect"})
            assert (await outgoing.get())["type"] == "websocket.accept"
            assert (await outgoing.get())["type"] == "websocket.send"
            assert len(pipe._subscribers) == 1
            if cancel:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                await incoming.put({"type": "websocket.disconnect", "code": 1000})
                await task
        assert not pipe._subscribers
        assert not asyncio.all_tasks() - initial


def test_websocket_disconnect_while_idle(sim: Path) -> None:
    """A client leaving while no snapshot is flowing (replay paused) must be released.

    Needs a real server: TestClient cancels the handler itself on exit and hides the problem.
    """
    import time

    import uvicorn
    from websockets.sync.client import connect

    settings = Settings(replay_path=sim, replay_speed=0, predictor="ctrv")
    src = ReplaySource(frame_to_batches(read_dir(sim / "synthetic.parquet")), speed=0)
    app = create_app(settings, source=src, autostart=False)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            assert time.monotonic() < deadline, "server did not start"
            time.sleep(0.02)
        port = server.servers[0].sockets[0].getsockname()[1]
        p: Pipeline = app.state.pipeline
        p.step(src.batches[0])
        with connect(f"ws://127.0.0.1:{port}/ws/traffic") as ws:
            ws.recv(timeout=5)
            assert len(p._subscribers) == 1
        deadline = time.monotonic() + 3
        while p._subscribers and time.monotonic() < deadline:
            time.sleep(0.02)
        assert not p._subscribers, "the handler never noticed the disconnect"
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        assert not thread.is_alive(), "server did not stop with a client connected"


def test_prometheus_metrics(sim: Path) -> None:
    from prometheus_client.parser import text_string_to_metric_families

    settings = Settings(replay_path=sim, replay_speed=0, predictor="ctrv")
    src = ReplaySource(frame_to_batches(read_dir(sim / "synthetic.parquet")), speed=0)
    app = create_app(settings, source=src, autostart=False)
    with TestClient(app) as client:
        p: Pipeline = app.state.pipeline
        for b in src.batches[:20]:
            snap = p.step(b)
            for hook in p.cycle_hooks:
                hook(snap)
        r = client.get("/metrics")
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
        families = {f.name: f for f in text_string_to_metric_families(r.text)}  # valid format
        assert families["sepwatch_cycles"].samples[0].value == 20
        assert families["sepwatch_tracks"].samples[0].value > 0
        stages = {s.labels["stage"] for s in families["sepwatch_stage_duration_seconds"].samples}
        assert {"track", "predict", "detect", "total"} <= stages
        count = [s for s in families["sepwatch_cycle_seconds"].samples if s.name.endswith("_count")]
        assert count[0].value == 20


async def test_paused_seek_with_bundled_models() -> None:
    root = Path(__file__).resolve().parents[1]
    src = ReplaySource.from_path(root / "data/sample", speed=1, loop=True)
    src.pause()
    pipeline = Pipeline(Settings(predictor="gbm", model_dir=root.parent / "models"), src)
    frames = pipeline.subscribe()
    pipeline.start()
    try:
        for offset in (1800, 1590):
            src.seek(src.start_t + offset)
            snap = await asyncio.wait_for(frames.get(), timeout=10)
            assert src.paused and snap["t"] == src.start_t + offset
            assert snap["predictor"] == "gbm"
            assert any(track["unc"] for track in snap["tracks"])
            assert any({a["a"], a["b"]} == {"315a33", "405581"} for a in snap["alerts"])
            assert frames.empty()
    finally:
        await pipeline.stop()
