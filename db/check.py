"""Run in the isolated db-test Compose project after applying the migration twice."""

import os
import time
from uuid import uuid4

import psycopg

from sepwatch.models import StateVector
from sepwatch.storage.timescale import Cycle, Recorder, postgres_writer

url = os.environ["SEPWATCH_DATABASE_URL"]
run = uuid4()
now = time.time()
alert = dict(
    id=1,
    a="aaa001",
    b="aaa002",
    first_seen=now,
    last_seen=now,
    status="new",
    max_level="stca",
    outcome=None,
)
cycles = []
for k in range(10):
    t = now + k
    states = tuple(
        StateVector(f"{i:06x}", None, t, 46, 7, 10000, None, 200, 30, 0, False) for i in range(1000)
    )
    events = ({**alert, "last_seen": t, "status": "resolved" if k == 9 else "new"},)
    tracks = tuple((s.icao24, now, t, s.callsign, "cruise") for s in states)
    cycles.append(Cycle(run, t, states, tracks, events, "cv"))

recorder = Recorder(postgres_writer(url))
start = time.perf_counter()
for cycle in cycles:
    recorder.submit(cycle)
recorder.close(timeout=30)
elapsed = time.perf_counter() - start
assert recorder.written == len(cycles), (recorder.written, recorder.failed, recorder.dropped)
with psycopg.connect(url) as conn:
    role = conn.execute("SELECT rolsuper FROM pg_roles WHERE rolname=current_user").fetchone()
    assert role == (False,)
    count = conn.execute("SELECT count(*) FROM state_vectors WHERE run_id=%s", (run,)).fetchone()[0]
    assert count == 10000
    assert conn.execute("SELECT count(*) FROM tracks WHERE run_id=%s", (run,)).fetchone()[0] == 1000
    assert conn.execute("SELECT status FROM alerts WHERE run_id=%s", (run,)).fetchall() == [
        ("resolved",)
    ]
    assert (
        conn.execute("SELECT count(*) FROM alert_events WHERE run_id=%s", (run,)).fetchone()[0]
        == 10
    )
print(f"Committed {count / elapsed:.0f} state vectors/s including tracks and alert events")
assert count / elapsed >= 5000
