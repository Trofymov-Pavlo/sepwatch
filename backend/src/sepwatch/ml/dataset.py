"""Dataset builder (SW-090).

Replays recorded batches through the same cleaner and tracker as the live pipeline. Every
`sample_every_s` seconds, for each confirmed track, we store the features and the real position
observed `h` seconds later (interpolated between reports). Targets are residuals with respect to
the constant-velocity extrapolation, in the aircraft frame. The CTRV residual is stored too, so
all baselines are evaluated on exactly the same samples.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import polars as pl

from sepwatch.geo.projection import wgs84_to_lv95
from sepwatch.ingest.cleaning import Cleaner
from sepwatch.ml.features import FEATURES, feature_matrix, frames, to_frame
from sepwatch.models import Batch, TrackStatus
from sepwatch.prediction.base import DEFAULT_HORIZONS
from sepwatch.prediction.kinematic import ConstantTurnPredictor
from sepwatch.storage.parquet import frame_to_batches, read_dir
from sepwatch.tracking.tracker import Tracker

log = logging.getLogger(__name__)
MAX_TARGET_GAP_S = 30.0


def _measurements(batches: list[Batch]) -> dict[str, np.ndarray]:
    """icao24 -> (M, 4) array of [t, x, y, z] reports, sorted by time."""
    rows = [
        (sv.icao24, sv.t, sv.lat, sv.lon, sv.alt_m)
        for b in batches
        for sv in b.states
        if sv.alt_m is not None and not sv.on_ground
    ]
    if not rows:
        return {}
    df = pl.DataFrame(rows, schema=["icao24", "t", "lat", "lon", "z"], orient="row")
    x, y = wgs84_to_lv95(df["lat"].to_numpy(), df["lon"].to_numpy())
    df = df.with_columns(pl.Series("x", x), pl.Series("y", y)).unique(["icao24", "t"])
    out: dict[str, np.ndarray] = {}
    for (icao,), part in df.sort("t").group_by(["icao24"]):
        out[str(icao)] = part.sort("t").select("t", "x", "y", "z").to_numpy()
    return out


def _targets(meas: np.ndarray, times: np.ndarray) -> np.ndarray:
    """Interpolated [x, y, z] at `times`, NaN where no report is close enough."""
    t = meas[:, 0]
    out = np.stack([np.interp(times, t, meas[:, k]) for k in (1, 2, 3)], axis=-1)
    idx = np.clip(np.searchsorted(t, times), 1, len(t) - 1)
    gap = np.minimum(np.abs(t[idx] - times), np.abs(t[idx - 1] - times))
    bad = (times < t[0]) | (times > t[-1]) | (gap > MAX_TARGET_GAP_S)
    out[bad] = np.nan
    return out


def build_day(
    path: Path, day: str, sample_every_s: float = 30.0, horizons: np.ndarray = DEFAULT_HORIZONS
) -> pl.DataFrame:
    batches = frame_to_batches(read_dir(path))
    meas = _measurements(batches)
    cleaner, tracker, ctrv = Cleaner(), Tracker(), ConstantTurnPredictor()
    feats, states, ctrv_pos, ids, t0s = [], [], [], [], []
    next_sample = batches[0].t
    for b in batches:
        tracks = tracker.update(Batch(b.t, cleaner.filter(b.states, b.t)))
        if b.t < next_sample:
            continue
        next_sample = b.t + sample_every_s
        tracks = [t for t in tracks if t.status == TrackStatus.CONFIRMED]
        if not tracks:
            continue
        feats.append(feature_matrix(tracks, b.t))
        states.append(np.stack([t.state_at(b.t) for t in tracks]))
        ctrv_pos.append(ctrv.predict(tracks, b.t, horizons).pos)
        ids += [t.icao24 for t in tracks]
        t0s += [b.t] * len(tracks)
    if not ids:
        return pl.DataFrame()
    f = np.concatenate(feats)
    s = np.concatenate(states)
    cp = np.concatenate(ctrv_pos)  # (N, H, 3)
    t0 = np.array(t0s)
    tgt = np.full((len(ids), len(horizons), 3), np.nan)
    for k, icao in enumerate(ids):
        m = meas.get(icao)
        if m is not None and len(m) > 1:
            tgt[k] = _targets(m, t0[k] + horizons)
    cv = s[:, None, :3] + s[:, None, 3:] * horizons[None, :, None]
    u, right = frames(s[:, 3:5])
    ra, rc = to_frame(tgt[..., :2] - cv[..., :2], u, right)
    rz = tgt[..., 2] - cv[..., 2]
    ca, cc = to_frame(tgt[..., :2] - cp[..., :2], u, right)
    cz = tgt[..., 2] - cp[..., 2]
    n, h = len(ids), len(horizons)
    cols: dict[str, np.ndarray] = {
        "day": np.repeat(np.array([day] * n), h),
        "icao24": np.repeat(np.array(ids), h),
        "t0": np.repeat(t0, h),
        "h": np.tile(horizons, n),
    }
    for j, name in enumerate(FEATURES):
        cols[name] = np.repeat(f[:, j], h)
    for name, arr in (
        ("ra", ra),
        ("rc", rc),
        ("rz", rz),
        ("ctrv_a", ca),
        ("ctrv_c", cc),
        ("ctrv_z", cz),
    ):
        cols[name] = arr.reshape(-1)
    df = pl.DataFrame(cols).filter(pl.col("ra").is_not_nan())
    log.info("dataset day built", extra={"day": day, "rows": df.height, "samples": n})
    return df


def build(paths: list[Path], out: Path) -> pl.DataFrame:
    df = pl.concat([build_day(p, p.name) for p in paths])
    out.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(out, compression="zstd")
    return df
