"""Select a continuous, dense two-hour sample without exporting aircraft identifiers."""

import secrets
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
import polars as pl

from sepwatch.storage.parquet import SCHEMA

WINDOW_S = 7200
MAX_GAP_S = 120
MAX_BYTES = 20_000_000


def extract_sample(source: Path, out: Path) -> int:
    """Rank complete windows by airborne position count. Never overwrite an existing sample."""
    files = sorted(source.rglob("*.parquet")) if source.is_dir() else [source]
    if not files:
        raise ValueError("no recordings found")
    if out.suffix != ".parquet":
        raise ValueError("output must be a .parquet file")
    if out.exists():
        raise FileExistsError(out)
    if source.is_dir() and out.resolve().is_relative_to(source.resolve()):
        raise ValueError("keep the export outside the source directory")
    raw = pl.scan_parquet(files, hive_partitioning=False).select(list(SCHEMA))
    counts = raw.filter(~pl.col("on_ground")).group_by("batch_t").len().sort("batch_t").collect()
    times = counts["batch_t"].to_numpy()
    if not len(times):
        raise ValueError("no airborne reports")
    # Split on recording outages before ranking. Endpoints are inclusive.
    segments = np.cumsum(np.diff(times, prepend=times[0]) > MAX_GAP_S)
    ends = np.searchsorted(times, times + WINDOW_S, side="right") - 1
    complete = (segments == segments[ends]) & (times[ends] - times >= WINDOW_S - MAX_GAP_S)
    if not np.any(complete):
        raise ValueError("need two hours of traffic without gaps over 120 s")
    sums = np.cumsum(counts["len"].to_numpy(), dtype=np.int64)
    totals = sums[ends] - np.r_[0, sums[:-1]]
    best = int(np.argmax(np.where(complete, totals, -1)))
    data = raw.filter(pl.col("batch_t").is_between(times[best], times[ends[best]])).collect()
    # Use a fresh, collision-free mapping per export. Trajectories are still potentially
    # identifiable, so the file is intended for local review before any publication.
    ids = sorted(data["icao24"].unique().to_list())
    secrets.SystemRandom().shuffle(ids)
    labels = [f"{i:06x}" for i in range(len(ids))]
    data = data.with_columns(
        pl.col("icao24").replace_strict(ids, labels),
        pl.lit(None, dtype=pl.String).alias("callsign"),
        pl.lit(None, dtype=pl.String).alias("squawk"),
    ).sort("batch_t", "icao24")
    out.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=out.parent) as tmp:
        data.write_parquet(tmp.name, compression="zstd")
        if Path(tmp.name).stat().st_size >= MAX_BYTES:
            raise ValueError("compressed sample exceeds the 20 MB limit")
        out.hardlink_to(tmp.name)
    return data.height
