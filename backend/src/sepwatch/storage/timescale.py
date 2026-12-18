"""Optional non-blocking SQL archive. One transaction per radar cycle."""

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from queue import Empty, Full, Queue
from threading import Event, Thread
from typing import Any
from uuid import UUID

from sepwatch.models import StateVector

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Cycle:
    run_id: UUID
    t: float
    states: tuple[StateVector, ...]
    tracks: tuple[tuple[str, float, float, str | None, str], ...]
    alerts: tuple[dict[str, Any], ...]
    predictor: str


class Recorder:
    """Single writer preserves ordering. Drop a cycle on overload or database failure."""

    def __init__(self, write: Callable[[Cycle], None], capacity: int = 32) -> None:
        if capacity < 1:
            raise ValueError("capacity must be positive")
        self.queue: Queue[Cycle] = Queue(capacity)
        self.written = self.failed = self.dropped = 0
        self._write = write
        self._stop = Event()
        self._thread = Thread(target=self._run, name="timescale", daemon=True)
        self._thread.start()

    def submit(self, cycle: Cycle) -> None:
        try:
            self.queue.put_nowait(cycle)
        except Full:
            self.dropped += 1
            log.warning("SQL queue full, dropped cycle", extra={"reports": len(cycle.states)})

    def _run(self) -> None:
        while not self._stop.is_set() or not self.queue.empty():
            try:
                cycle = self.queue.get(timeout=0.1)
            except Empty:
                continue
            try:
                self._write(cycle)
                self.written += 1
            except Exception as exc:
                self.failed += 1
                # Driver messages can contain connection details and raw rows.
                log.warning("SQL cycle lost", extra={"error_type": type(exc).__name__})

    def close(self, timeout: float = 6.0) -> None:
        self._stop.set()
        self._thread.join(timeout)
        if self._thread.is_alive():
            log.warning("SQL shutdown timed out", extra={"queued": self.queue.qsize()})


def _utc(t: float) -> datetime:
    return datetime.fromtimestamp(t, UTC)


def postgres_writer(url: str) -> Callable[[Cycle], None]:
    import psycopg

    def write(cycle: Cycle) -> None:
        run, now = cycle.run_id, _utc(cycle.t)
        with (
            psycopg.connect(url, connect_timeout=3, options="-c statement_timeout=5000") as conn,
            conn.cursor() as cur,
        ):
            if cycle.states:
                with cur.copy(
                    "COPY state_vectors (t, run_id, batch_t, icao24, callsign, lat, lon, "
                    "baro_alt_m, geo_alt_m, gs_ms, track_deg, vrate_ms, on_ground, squawk, "
                    "last_contact) FROM STDIN"
                ) as stream:
                    for s in cycle.states:
                        stream.write_row(
                            (
                                _utc(s.t),
                                run,
                                now,
                                s.icao24,
                                s.callsign,
                                s.lat,
                                s.lon,
                                s.baro_alt_m,
                                s.geo_alt_m,
                                s.gs_ms,
                                s.track_deg,
                                s.vrate_ms,
                                s.on_ground,
                                s.squawk,
                                _utc(s.last_contact) if s.last_contact is not None else None,
                            )
                        )
            if cycle.tracks:
                cur.executemany(
                    """INSERT INTO tracks (run_id, icao24, first_seen, last_seen, callsign, phase)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        ON CONFLICT (run_id, icao24, first_seen) DO UPDATE SET
                        last_seen = excluded.last_seen, callsign = excluded.callsign,
                        phase = excluded.phase""",
                    [
                        (run, code, _utc(start), _utc(end), cs, phase)
                        for code, start, end, cs, phase in cycle.tracks
                    ],
                )
            if cycle.alerts:
                cur.executemany(
                    """INSERT INTO alerts (run_id, alert_id, a, b, first_seen, last_seen,
                        status, max_level, outcome, predictor)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                        ON CONFLICT (run_id, alert_id) DO UPDATE SET
                        last_seen = excluded.last_seen, status = excluded.status,
                        max_level = excluded.max_level, outcome = excluded.outcome""",
                    [
                        (
                            run,
                            a["id"],
                            a["a"],
                            a["b"],
                            _utc(a["first_seen"]),
                            _utc(a["last_seen"]),
                            a["status"],
                            a["max_level"],
                            a["outcome"],
                            cycle.predictor,
                        )
                        for a in cycle.alerts
                    ],
                )
                with cur.copy(
                    "COPY alert_events (t, run_id, alert_id, payload) FROM STDIN"
                ) as stream:
                    for alert in cycle.alerts:
                        stream.write_row((now, run, alert["id"], json.dumps(alert)))

    return write
