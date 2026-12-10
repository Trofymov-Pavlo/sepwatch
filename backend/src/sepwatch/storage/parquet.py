"""Parquet storage of raw reports, shared by the recorder, the replay and the ML pipeline."""

from __future__ import annotations

import time
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import polars as pl

from sepwatch.models import Batch, StateVector

SCHEMA: dict[str, Any] = {
    "batch_t": pl.Float64(),
    "icao24": pl.Utf8(),
    "callsign": pl.Utf8(),
    "t": pl.Float64(),
    "lat": pl.Float64(),
    "lon": pl.Float64(),
    "baro_alt_m": pl.Float64(),
    "geo_alt_m": pl.Float64(),
    "gs_ms": pl.Float64(),
    "track_deg": pl.Float64(),
    "vrate_ms": pl.Float64(),
    "on_ground": pl.Boolean(),
    "squawk": pl.Utf8(),
    "last_contact": pl.Float64(),
}


def batches_to_frame(batches: list[Batch]) -> pl.DataFrame:
    rows = [{"batch_t": b.t, **asdict(sv)} for b in batches for sv in b.states]
    return pl.DataFrame(rows, schema=SCHEMA)


def frame_to_batches(df: pl.DataFrame) -> list[Batch]:
    df = df.sort(["batch_t", "icao24"])
    batches: list[Batch] = []
    cols = [c for c in SCHEMA if c != "batch_t"]
    for (bt,), part in df.group_by(["batch_t"], maintain_order=True):
        states = [StateVector(**row) for row in part.select(cols).iter_rows(named=True)]
        batches.append(Batch(t=float(bt), states=states))  # type: ignore[arg-type,unused-ignore]
    return batches


def read_dir(path: Path) -> pl.DataFrame:
    files = sorted(path.rglob("*.parquet")) if path.is_dir() else [path]
    if not files:
        raise FileNotFoundError(f"no parquet files under {path}")
    return pl.concat(
        [pl.read_parquet(f).select(list(SCHEMA)).cast(pl.Schema(SCHEMA)) for f in files]
    )


def write_batches(batches: list[Batch], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    batches_to_frame(batches).write_parquet(path, compression="zstd")


class ParquetRecorder:
    """Buffers batches and flushes them as part files.

    Layout: <root>/date=YYYY-MM-DD/hour=HH/part-*.parquet.

    Parquet files cannot be appended to, so we flush every `flush_every_s` seconds (and on hour
    change) to bound the data lost on a crash.
    """

    def __init__(self, root: Path, flush_every_s: float = 600.0) -> None:
        self.root = root
        self.flush_every_s = flush_every_s
        self._buf: list[Batch] = []
        self._last_flush = time.monotonic()
        self._hour_key: str | None = None
        self.rows_written = 0

    @staticmethod
    def _key(t: float) -> str:
        d = datetime.fromtimestamp(t, UTC)
        return f"date={d:%Y-%m-%d}/hour={d:%H}"

    def add(self, batch: Batch) -> None:
        key = self._key(batch.t)
        if self._hour_key is not None and key != self._hour_key:
            self.flush()
        self._hour_key = key
        self._buf.append(batch)
        if time.monotonic() - self._last_flush >= self.flush_every_s:
            self.flush()

    def flush(self) -> Path | None:
        self._last_flush = time.monotonic()
        if not self._buf or self._hour_key is None:
            return None
        n = sum(len(b.states) for b in self._buf)
        path = self.root / self._hour_key / f"part-{int(self._buf[0].t)}.parquet"
        write_batches(self._buf, path)
        self.rows_written += n
        self._buf = []
        return path
