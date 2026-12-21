"""Real-time cycle orchestration (SW-060), ground-truth outcome of alerts (SW-054)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import numpy as np

from sepwatch.alerts.manager import Alert, AlertManager
from sepwatch.config import Settings
from sepwatch.conflict.detector import ConflictDetector, DetectorParams
from sepwatch.geo.units import M_PER_NM, m_to_ft
from sepwatch.geo.zones import ZoneMap
from sepwatch.ingest.base import TrafficSource
from sepwatch.ingest.cleaning import Cleaner
from sepwatch.ingest.replay import ReplaySource
from sepwatch.models import AlertStatus, Batch
from sepwatch.prediction.base import Predictor
from sepwatch.prediction.registry import make_predictor
from sepwatch.snapshot import SCHEMA_VERSION, alert_payload, prediction_paths, tracks_payload
from sepwatch.stats_history import StatsHistory
from sepwatch.storage.timescale import Cycle, Recorder, postgres_writer
from sepwatch.tracking.tracker import Tracker

log = logging.getLogger(__name__)


@dataclass
class CycleStats:
    cycle: int = 0
    reports: int = 0
    tracks: int = 0
    timings_ms: dict[str, float] = field(default_factory=dict)
    outcomes: dict[str, int] = field(
        default_factory=lambda: {"true_conflict": 0, "near": 0, "false_alert": 0}
    )


class Pipeline:
    def __init__(self, settings: Settings, source: TrafficSource) -> None:
        self.settings = settings
        self.recorder: Recorder | None = None
        self.source = source
        self.run_id = uuid4()
        self.cleaner = Cleaner()
        self.tracker = Tracker()
        self.zones = ZoneMap.from_file(settings.zones_path) if settings.zones_path else None
        self.detector = ConflictDetector(
            DetectorParams(
                sep_h_nm=settings.sep_horizontal_nm,
                sep_v_ft=settings.sep_vertical_ft,
                stca_horizon_s=settings.stca_horizon_s,
                mtcd_horizon_s=settings.mtcd_horizon_s,
                probability_threshold=settings.conflict_probability_threshold,
                mc_samples=settings.mc_samples,
                zones=self.zones,
            )
        )
        self.alerts = AlertManager(settings.alert_confirm_cycles, settings.alert_resolve_cycles)
        self.predictor: Predictor = make_predictor(settings.predictor, settings.model_dir)
        self.times = self.detector.sample_times(settings.detection_step_s)
        self._compare_predictors: dict[str, Predictor] = {}  # loaded on demand (SW-078)
        self.stats = CycleStats()
        self.stats_history = StatsHistory()  # survives replay loops and seeks
        self.history: deque[dict[str, Any]] = deque(maxlen=2000)  # closed alerts
        self.last_snapshot: dict[str, Any] | None = None
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self.cycle_hooks: list[Callable[[dict[str, Any]], None]] = []  # e.g. metrics
        self._task: asyncio.Task[None] | None = None

    # ------------------------------------------------------------------ control
    def set_predictor(self, name: str) -> None:
        self.predictor = make_predictor(name, self.settings.model_dir)
        log.info("predictor changed", extra={"predictor": self.predictor.name})

    def compare(
        self, icao24: str, names: list[str], horizons: np.ndarray
    ) -> dict[str, list[list[float]]] | None:
        """Predicted path of one track with several predictors, on the last cycle (SW-078).

        None if the track is unknown. Cheap enough to call every cycle for one aircraft.
        """
        track = self.tracker.tracks.get(icao24)
        if track is None:
            return None
        paths = {}
        for name in names:
            if name not in self._compare_predictors:
                self._compare_predictors[name] = make_predictor(name, self.settings.model_dir)
            traj = self._compare_predictors[name].predict([track], self.tracker.t, horizons)
            paths[name] = prediction_paths(traj)[0]
        return paths

    def reset(self) -> None:
        """Called when time jumps backwards (replay seek or loop)."""
        self.run_id = uuid4()
        self.cleaner = Cleaner()
        self.tracker = Tracker()
        self.alerts = AlertManager(
            self.settings.alert_confirm_cycles, self.settings.alert_resolve_cycles
        )

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=2)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    # ------------------------------------------------------------------ cycle
    def step(self, batch: Batch) -> dict[str, Any]:
        timings: dict[str, float] = {}
        t_start = time.perf_counter()

        def lap(name: str, since: float) -> float:
            now = time.perf_counter()
            timings[name] = round((now - since) * 1000, 2)
            return now

        if batch.t < self.tracker.t - 1.0:
            self.reset()
        states = self.cleaner.filter(batch.states, batch.t)
        t = lap("clean", t_start)
        tracks = self.tracker.update(Batch(batch.t, states))
        t = lap("track", t)
        traj = self.predictor.predict(tracks, batch.t, self.times)
        t = lap("predict", t)
        candidates = self.detector.detect(traj)
        t = lap("detect", t)
        active = self.alerts.update(candidates, batch.t)
        for al in active:
            al.predictor = al.predictor or self.predictor.name
        self.stats_history.record(batch.t, len(tracks), active)
        self._observe_outcomes(batch.t)
        closed_alerts = self.alerts.drain_closed()
        for closed in closed_alerts:
            self._close(closed)
        t = lap("alerts", t)

        callsigns = {tr.icao24: tr.callsign for tr in tracks}
        snapshot: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "t": batch.t,
            "mode": self.source.mode,
            "predictor": self.predictor.name,
            "tracks": tracks_payload(tracks, batch.t, traj),
            "alerts": [alert_payload(a, callsigns) for a in active],
        }
        if self.recorder is not None:
            events = [*snapshot["alerts"], *(alert_payload(a, {}) for a in closed_alerts)]
            self.recorder.submit(
                Cycle(
                    self.run_id,
                    batch.t,
                    tuple(batch.states),
                    tuple(
                        (tr.icao24, tr.first_seen, tr.t, tr.callsign, tr.phase.value)
                        for tr in tracks
                    ),
                    tuple(events),
                    self.predictor.name,
                )
            )
        lap("serialize", t)
        timings["total"] = round((time.perf_counter() - t_start) * 1000, 2)
        self.stats.cycle += 1
        self.stats.reports = len(batch.states)
        self.stats.tracks = len(tracks)
        self.stats.timings_ms = timings
        snapshot["stats"] = self.stats_payload()
        self.last_snapshot = snapshot
        return snapshot

    def _observe_outcomes(self, t: float) -> None:
        """Track the separation actually observed for each alert (ground truth, SW-054)."""
        for al in self.alerts.alerts.values():
            ta, tb = self.tracker.tracks.get(al.a), self.tracker.tracks.get(al.b)
            if ta is None or tb is None:
                continue
            pa, pb = ta.state_at(t)[:3], tb.state_at(t)[:3]
            dh = float(np.hypot(*(pa[:2] - pb[:2]))) / M_PER_NM
            dv = float(m_to_ft(abs(pa[2] - pb[2])))
            if al.observed_min_h_nm is None or dh < al.observed_min_h_nm:
                al.observed_min_h_nm = round(dh, 2)
                al.observed_v_at_min_ft = round(dv)
            v_ok = dv < self.settings.sep_vertical_ft - self.detector.params.vertical_tolerance_ft
            sep_h = al.candidate.sep_h_nm  # the minimum of the zone of this pair
            if v_ok and dh < sep_h:
                al.outcome = "true_conflict"
            elif al.outcome is None and v_ok and dh < 1.5 * sep_h:
                al.outcome = "near"

    def _close(self, al: Alert) -> None:
        if al.status == AlertStatus.PENDING:
            return
        al.outcome = al.outcome or "false_alert"
        self.stats.outcomes[al.outcome] = self.stats.outcomes.get(al.outcome, 0) + 1
        self.history.append(alert_payload(al, {}))
        if al.predictor is not None:
            self.stats_history.close(al.predictor, al.outcome)

    def stats_payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "cycle": self.stats.cycle,
            "reports": self.stats.reports,
            "tracks": self.stats.tracks,
            "timings_ms": self.stats.timings_ms,
            "outcomes": self.stats.outcomes,
            "rejections": dict(self.cleaner.rejections),
        }
        if self.recorder is not None:
            out["database"] = {
                "queued": self.recorder.queue.qsize(),
                "written": self.recorder.written,
                "failed": self.recorder.failed,
                "dropped": self.recorder.dropped,
            }
        budget = getattr(self.source, "budget", None)
        if budget is not None:
            out["credits_left"] = budget.remaining(datetime.now(UTC))
        return out

    # ------------------------------------------------------------------ loop
    async def run(self) -> None:
        while True:
            try:
                batch = await self.source.next_batch()
            except StopAsyncIteration:
                log.info("source exhausted")
                return
            try:
                if isinstance(self.source, ReplaySource) and self.source.seek_history is not None:
                    self.reset()
                    history = self.source.seek_history
                    confirm = self.settings.alert_confirm_cycles - 1
                    for i, previous in enumerate(history):
                        clean = self.cleaner.filter(previous.states, previous.t)
                        tracks = self.tracker.update(Batch(previous.t, clean))
                        # Prime confirmation without publishing or archiving past frames.
                        if i >= len(history) - confirm:
                            traj = self.predictor.predict(tracks, previous.t, self.times)
                            self.alerts.update(self.detector.detect(traj), previous.t)
                snap = self.step(batch)
            except Exception:
                log.exception("cycle failed")
                continue
            log.debug("cycle", extra={k: snap["stats"][k] for k in ("cycle", "tracks")})
            for hook in self.cycle_hooks:
                hook(snap)
            for q in list(self._subscribers):
                if q.full():
                    q.get_nowait()  # slow client: drop the oldest snapshot
                q.put_nowait(snap)

    def start(self) -> None:
        if self.settings.database_url:
            writer = postgres_writer(self.settings.database_url.get_secret_value())
            self.recorder = Recorder(writer)
        self._task = asyncio.create_task(self.run(), name="pipeline")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        if self.recorder is not None:
            await asyncio.to_thread(self.recorder.close)
        await self.source.close()
