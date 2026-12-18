from threading import Event
from uuid import uuid4

import pytest
from pydantic import SecretStr

from sepwatch.config import Settings
from sepwatch.ingest.replay import ReplaySource
from sepwatch.models import Batch
from sepwatch.pipeline import Pipeline
from sepwatch.storage.timescale import Cycle, Recorder
from tests.helpers import X0, Y0, make_sv


def test_overload_does_not_wait_and_drains_in_order(caplog: pytest.LogCaptureFixture) -> None:
    entered, release = Event(), Event()
    received = []

    def blocked(cycle: Cycle) -> None:
        entered.set()
        assert release.wait(3)
        received.append(cycle.t)

    recorder = Recorder(blocked, capacity=1)
    try:
        recorder.submit(Cycle(uuid4(), 1, (), (), (), "cv"))
        assert entered.wait(1)
        recorder.submit(Cycle(uuid4(), 2, (), (), (), "cv"))
        recorder.submit(Cycle(uuid4(), 3, (), (), (), "cv"))
        assert recorder.dropped == 1
        assert "queue full" in caplog.text
    finally:
        release.set()
        recorder.close()
    assert received == [1, 2]


def test_writer_recovers_without_logging_secrets(caplog: pytest.LogCaptureFixture) -> None:
    def flaky(cycle: Cycle) -> None:
        if cycle.t == 1:
            raise ConnectionError("password-must-stay-private")

    recorder = Recorder(flaky)
    for t in (1, 2):
        recorder.submit(Cycle(uuid4(), t, (), (), (), "cv"))
    recorder.close()
    assert recorder.failed == recorder.written == 1
    assert "SQL cycle lost" in caplog.text
    assert "password-must-stay-private" not in caplog.text


async def test_pipeline_archives_raw_data_and_final_outcome(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cycles: list[Cycle] = []
    monkeypatch.setattr("sepwatch.pipeline.postgres_writer", lambda url: cycles.append)
    batches = []
    for t in range(0, 220, 10):
        states = [make_sv("a", t, X0 + t * 100, Y0, 9000, 100, 0)]
        if t < 50:
            states.append(make_sv("b", t, X0 + t * 100, Y0 + 300, 9000, 100, 0))
        batches.append(Batch(t, states))
    pipe = Pipeline(
        Settings(predictor="cv", database_url=SecretStr("test")),
        ReplaySource(batches, speed=0),
    )
    pipe.start()
    try:
        assert pipe._task is not None
        await pipe._task
        pipe.step(batches[0])
    finally:
        await pipe.stop()
    assert cycles[0].states == tuple(batches[0].states)
    assert cycles[0].tracks == ()
    assert cycles[2].tracks[0][:3] == ("a", 0, 20)
    assert cycles[-1].run_id != cycles[0].run_id
    assert pipe.stats_payload()["database"]["written"] == len(batches) + 1
    events = [a for cycle in cycles for a in cycle.alerts]
    assert cycles[-2].alerts == ()
    assert pipe.history[-1]["outcome"] == "true_conflict"
    assert events[0]["status"] == "new"
    assert events[-1]["status"] == "resolved"
    assert events[-1]["outcome"] == "true_conflict"
