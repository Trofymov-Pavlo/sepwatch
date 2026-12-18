"""Compact completed UTC recorder partitions for replay and ML (SW-063)."""

import logging
import time
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

import polars as pl

from sepwatch.logging_setup import setup_logging
from sepwatch.storage.parquet import SCHEMA

log = logging.getLogger(__name__)


def export_day(source: Path, destination: Path, day: date) -> Path | None:
    partition = f"date={day.isoformat()}"
    parts = sorted((source / partition).glob("hour=*/part-*.parquet"))
    if not parts:
        return None
    target = destination / partition / "traffic.parquet"
    if target.exists() and all(p.stat().st_mtime_ns <= target.stat().st_mtime_ns for p in parts):
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    data = (
        pl.scan_parquet(parts, hive_partitioning=False).select(list(SCHEMA)).cast(pl.Schema(SCHEMA))
    )
    # A replay must see either the previous snapshot or the fully written replacement.
    with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        pending = Path(tmp.name)
    try:
        data.sink_parquet(pending, compression="zstd")
        pending.chmod(0o644)
        pending.replace(target)
    finally:
        pending.unlink(missing_ok=True)
    return target


def catch_up(source: Path, destination: Path, today: date) -> None:
    for folder in sorted(source.glob("date=????-??-??")):
        try:
            day = date.fromisoformat(folder.name.removeprefix("date="))
            if day < today and export_day(source, destination, day):
                log.info("exported daily traffic", extra={"day": str(day)})
        except (ValueError, OSError, pl.exceptions.PolarsError):
            log.exception("daily export failed", extra={"partition": folder.name})


if __name__ == "__main__":
    setup_logging()
    while True:
        catch_up(Path("data/raw"), Path("data/processed/daily"), datetime.now(UTC).date())
        time.sleep(3600)
