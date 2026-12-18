"""FastAPI application: WebSocket feed and REST endpoints (SW-064, SW-065)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal

import anyio
import numpy as np
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel

from sepwatch.api.metrics import make_registry
from sepwatch.config import Settings, SourceMode, get_settings
from sepwatch.geo.projection import lv95_to_wgs84
from sepwatch.geo.reference import REFERENCE
from sepwatch.ingest.base import TrafficSource
from sepwatch.ingest.replay import ReplaySource
from sepwatch.pipeline import Pipeline
from sepwatch.prediction.registry import available

log = logging.getLogger(__name__)


def build_source(settings: Settings) -> TrafficSource:
    if settings.mode == SourceMode.LIVE:
        from sepwatch.ingest.opensky import OpenSkySource

        return OpenSkySource(settings)
    return ReplaySource.from_path(
        settings.replay_path, speed=settings.replay_speed, loop=settings.replay_loop
    )


class ReplayControl(BaseModel):
    action: Literal["play", "pause", "speed", "seek"]
    value: float | None = None


class PredictorChoice(BaseModel):
    name: str


async def _wait_disconnect(ws: WebSocket) -> None:
    """Return when the client disconnects (or the server shuts down); ignore what it sends."""
    while True:
        if (await ws.receive())["type"] == "websocket.disconnect":
            return


def create_app(
    settings: Settings | None = None, source: TrafficSource | None = None, autostart: bool = True
) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        pipeline = Pipeline(settings, source or build_source(settings))
        app.state.pipeline = pipeline
        app.state.metrics, cycle_hist = make_registry(pipeline)
        pipeline.cycle_hooks.append(
            lambda snap: cycle_hist.observe(snap["stats"]["timings_ms"]["total"] / 1000.0)
        )
        if autostart:
            pipeline.start()
        log.info("pipeline started", extra={"mode": pipeline.source.mode})
        try:
            yield
        finally:
            await pipeline.stop()

    app = FastAPI(title="SepWatch", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def pipe(request: Request) -> Pipeline:
        p: Pipeline = request.app.state.pipeline
        return p

    def replay_source(request: Request) -> ReplaySource:
        src = pipe(request).source
        if not isinstance(src, ReplaySource):
            raise HTTPException(409, "not in replay mode")
        return src

    @app.get("/health")
    async def health(request: Request) -> dict[str, Any]:
        p = pipe(request)
        return {"status": "ok", "mode": p.source.mode, "cycle": p.stats.cycle}

    @app.get("/metrics", include_in_schema=False)
    async def metrics(request: Request) -> Response:
        return Response(generate_latest(request.app.state.metrics), media_type=CONTENT_TYPE_LATEST)

    @app.get("/api/stats")
    async def stats(request: Request) -> dict[str, Any]:
        return pipe(request).stats_payload()

    @app.get("/api/stats/history")
    async def stats_history(request: Request) -> dict[str, Any]:
        """Series of the statistics page (SW-07A)."""
        return pipe(request).stats_history.payload()

    @app.get("/api/alerts")
    async def alerts(
        request: Request,
        level: str | None = None,
        since: float | None = None,
        until: float | None = None,
    ) -> dict[str, Any]:
        p = pipe(request)
        active = (p.last_snapshot or {}).get("alerts", [])
        hist = list(p.history)

        def keep(a: dict[str, Any]) -> bool:
            return (
                (level is None or a["max_level"] == level)
                and (since is None or a["last_seen"] >= since)
                and (until is None or a["first_seen"] <= until)
            )

        return {
            "active": [a for a in active if keep(a)],
            "history": [a for a in reversed(hist) if keep(a)],
        }

    @app.post("/api/alerts/{alert_id}/ack")
    async def ack(alert_id: int, request: Request) -> dict[str, bool]:
        if not pipe(request).alerts.acknowledge(alert_id):
            raise HTTPException(404, "no active alert with this id")
        return {"ok": True}

    @app.get("/api/tracks/{icao24}/history")
    async def track_history(icao24: str, request: Request) -> dict[str, Any]:
        tr = pipe(request).tracker.tracks.get(icao24.lower())
        if tr is None:
            raise HTTPException(404, "unknown track")
        hist = list(tr.history)
        lat, lon = lv95_to_wgs84([h[1] for h in hist], [h[2] for h in hist])
        return {
            "id": tr.icao24,
            "callsign": tr.callsign,
            "points": [
                {"t": h[0], "lat": float(la), "lon": float(lo), "alt_m": h[3]}
                for h, la, lo in zip(hist, lat, lon, strict=True)
            ],
        }

    @app.get("/api/tracks/{icao24}/predictions")
    async def track_predictions(
        icao24: str, request: Request, names: Annotated[list[str], Query()]
    ) -> dict[str, Any]:
        """Same aircraft, several predictors: lets the display overlay them (SW-078)."""
        p = pipe(request)
        known = available(settings.model_dir)
        if not names or any(n not in known for n in names):
            raise HTTPException(422, f"names must be among {known}")
        horizons = np.arange(0.0, 601.0, 30.0)
        paths = p.compare(icao24.lower(), names, horizons)
        if paths is None:
            raise HTTPException(404, "unknown track")
        return {"t": p.tracker.t, "horizons": horizons.tolist(), "paths": paths}

    @app.get("/api/reference")
    async def reference() -> dict[str, Any]:
        return REFERENCE

    @app.get("/api/zones")
    async def zones(request: Request) -> dict[str, Any]:
        """Zones with their own horizontal minimum, for display (SW-056)."""
        z = pipe(request).zones
        return {
            "default_sep_h_nm": settings.sep_horizontal_nm,
            "zones": [] if z is None else z.payload(),
        }

    @app.get("/api/replay")
    async def replay_info(request: Request) -> dict[str, Any]:
        src = replay_source(request)
        return {
            "name": src.name,
            "start": src.start_t,
            "end": src.end_t,
            "current": src.current_t,
            "speed": src.speed,
            "paused": src.paused,
        }

    @app.post("/api/replay/control")
    async def replay_control(body: ReplayControl, request: Request) -> dict[str, Any]:
        src = replay_source(request)
        if body.action == "play":
            src.play()
        elif body.action == "pause":
            src.pause()
        elif body.action == "speed":
            if body.value is None or body.value <= 0 or body.value > 120:
                raise HTTPException(422, "speed must be in (0, 120]")
            src.set_speed(body.value)
        elif body.action == "seek":
            if body.value is None:
                raise HTTPException(422, "seek needs a time")
            src.seek(body.value)
        return await replay_info(request)

    @app.get("/api/predictor")
    async def predictor(request: Request) -> dict[str, Any]:
        p = pipe(request)
        return {"active": p.predictor.name, "available": available(settings.model_dir)}

    @app.post("/api/predictor")
    async def set_predictor(body: PredictorChoice, request: Request) -> dict[str, Any]:
        p = pipe(request)
        if body.name not in available(settings.model_dir):
            raise HTTPException(422, f"unknown predictor {body.name!r}")
        p.set_predictor(body.name)
        return {"active": p.predictor.name}

    @app.websocket("/ws/traffic")
    async def ws_traffic(ws: WebSocket) -> None:
        await ws.accept()
        p: Pipeline = ws.app.state.pipeline
        q = p.subscribe()
        # Sending is the only way to notice a gone client, and nothing is sent while the
        # replay is paused: watch for the disconnect message as well.
        gone = asyncio.ensure_future(_wait_disconnect(ws))
        nxt: asyncio.Future[dict[str, Any]] | None = None
        try:
            if p.last_snapshot is not None:
                await ws.send_json(p.last_snapshot)
            while True:
                nxt = asyncio.ensure_future(q.get())
                await asyncio.wait({nxt, gone}, return_when=asyncio.FIRST_COMPLETED)
                if gone.done():
                    break
                await ws.send_json(nxt.result())
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            p.unsubscribe(q)
            pending: list[asyncio.Future[Any]] = [gone] if nxt is None else [gone, nxt]
            for task in pending:
                task.cancel()
            # A client may cancel its request scope during disconnect. Finish reaping
            # the two local tasks even if the scope has already been cancelled.
            with anyio.CancelScope(shield=True):
                await asyncio.gather(*pending, return_exceptions=True)
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await ws.close()

    return app
