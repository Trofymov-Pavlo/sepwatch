from datetime import date
from pathlib import Path

import polars as pl
import pytest

from sepwatch.models import Batch
from sepwatch.storage.daily import catch_up, export_day
from sepwatch.storage.parquet import ParquetRecorder, frame_to_batches, read_dir
from tests.helpers import X0, Y0, make_sv


def test_daily_catch_up_and_retry(tmp_path: Path) -> None:
    raw, daily = tmp_path / "raw", tmp_path / "daily"
    recorder = ParquetRecorder(raw, flush_every_s=0)
    for t in (10, 3610, 86410, 172810):
        recorder.add(Batch(t, [make_sv("abc123", t, X0, Y0, 5000, 200, 0)]))
    today = date(1970, 1, 3)
    catch_up(raw, daily, today)
    catch_up(raw, daily, today)
    assert len(list(daily.rglob("*.parquet"))) == 2
    assert [b.t for b in frame_to_batches(read_dir(daily))] == [10, 3610, 86410]
    assert export_day(raw, daily, date(1970, 1, 1)) is None
    recorder.add(Batch(7200, [make_sv("abc123", 7200, X0, Y0, 5000, 200, 0)]))
    catch_up(raw, daily, today)
    assert [b.t for b in frame_to_batches(read_dir(daily))] == [10, 3610, 7200, 86410]


def test_broken_input_preserves_previous_snapshot(tmp_path: Path) -> None:
    raw, daily = tmp_path / "raw", tmp_path / "daily"
    recorder = ParquetRecorder(raw, flush_every_s=0)
    recorder.add(Batch(10, [make_sv("abc123", 10, X0, Y0, 5000, 200, 0)]))
    day = date(1970, 1, 1)
    target = export_day(raw, daily, day)
    assert target is not None
    original = target.read_bytes()
    next(raw.rglob("*.parquet")).write_bytes(b"partial")
    with pytest.raises(pl.exceptions.PolarsError):
        export_day(raw, daily, day)
    assert target.read_bytes() == original
    assert list(target.parent.iterdir()) == [target]
