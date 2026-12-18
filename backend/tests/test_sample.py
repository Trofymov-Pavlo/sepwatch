from dataclasses import replace
from pathlib import Path

import pytest

from sepwatch.config import Settings
from sepwatch.ingest.replay import ReplaySource
from sepwatch.models import Batch
from sepwatch.pipeline import Pipeline
from sepwatch.storage.parquet import read_dir, write_batches
from sepwatch.storage.sample import MAX_BYTES, extract_sample
from tests.helpers import X0, Y0, make_sv


def test_dense_window_and_pseudonyms(tmp_path: Path) -> None:
    raw = tmp_path / "source.parquet"
    out = tmp_path / "sample.parquet"
    batches = []
    for t in range(0, 14401, 60):
        sv = make_sv("aabbcc", t, X0, Y0, 9000, 150, 0)
        states = [replace(sv, squawk="1234")]
        if t >= 7200:
            states.append(replace(sv, icao24="ddeeff"))
        batches.append(Batch(t, states))
    write_batches(batches, raw)
    assert extract_sample(raw, out) == 242
    frame = read_dir(out)
    assert frame["batch_t"].min() == 7200
    assert frame["batch_t"].max() == 14400
    assert frame["callsign"].null_count() == frame["squawk"].null_count() == frame.height
    assert set(frame["icao24"]) == {"000000", "000001"}
    with pytest.raises(FileExistsError):
        extract_sample(raw, out)
    write_batches(batches[:90] + batches[160:], raw)
    with pytest.raises(ValueError, match="two hours"):
        extract_sample(raw, tmp_path / "broken.parquet")


async def test_packaged_sample_replays_and_loops(tmp_path: Path) -> None:
    sample = Path(__file__).resolve().parents[1] / "data/sample"
    assert sum(p.stat().st_size for p in sample.glob("*.parquet")) < MAX_BYTES
    out = tmp_path / "sample.parquet"
    assert extract_sample(sample, out) > 0
    assert out.stat().st_size < MAX_BYTES
    for path in (sample, out):
        src = ReplaySource.from_path(path, speed=0, loop=True)
        pipeline = Pipeline(Settings(predictor="cv"), src)
        for _ in range(10):
            pipeline.step(await src.next_batch())
        assert pipeline.stats.tracks > 0
        src.seek(src.end_t)
        assert (await src.next_batch()).t == src.end_t
        assert (await src.next_batch()).t == src.start_t
        await pipeline.stop()
