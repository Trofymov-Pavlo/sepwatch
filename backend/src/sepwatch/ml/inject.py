"""Realistic conflict injection into recorded traffic (SW-096).

Recorded traffic has almost no loss of separation: controllers prevent it. To measure recall, we
take two real flights and move one of them in time so that their real paths cross below the
minima (or just above them, for near misses). Paths, speeds and manoeuvres stay the recorded
ones; only the timing of one flight changes, and the ground truth is known.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import polars as pl
from numpy.typing import NDArray
from scipy.spatial import cKDTree

from sepwatch.conflict.detector import DetectorParams
from sepwatch.geo.projection import wgs84_to_lv95
from sepwatch.geo.units import M_PER_NM, ft_to_m
from sepwatch.storage.parquet import SCHEMA, read_dir

log = logging.getLogger(__name__)

STEP_S = 10.0  # common time grid; shifts are multiples of it
MAX_GAP_S = 60.0  # no interpolation across longer holes in a flight
MIN_ALT_M = 3000.0  # below, aircraft near airports are legitimately close
HISTORY_S = 300.0  # both flights are visible this long before the closest approach
MIN_ANGLE_DEG = 15.0  # crossing angle, to avoid two flights following the same route
CONFLICT_NM = (0.0, 4.75)  # margins around 5 NM: the tracker smooths positions
NEAR_NM = (5.25, 8.0)
TRIES_PER_FLIGHT = 30


@dataclass(frozen=True)
class Flight:
    icao24: str
    k: NDArray[np.int64]  # grid steps since the start of the day, increasing
    pos: NDArray[np.float64]  # (n, 3): LV95 x, y and altitude in meters


@dataclass(frozen=True)
class Injection:
    a: str  # untouched flight
    b: str  # flight moved in time
    shift_s: float
    t_crossing: float  # time of the closest approach
    miss_nm: float
    vertical_ft: float
    is_conflict: bool


def flights_on_grid(df: pl.DataFrame, t0: float) -> list[Flight]:
    """Airborne positions of each aircraft, interpolated on the common time grid."""
    df = df.filter(~pl.col("on_ground")).with_columns(alt=pl.coalesce("baro_alt_m", "geo_alt_m"))
    df = df.drop_nulls(["lat", "lon", "alt"]).unique(["icao24", "t"], keep="first")
    x, y = wgs84_to_lv95(df["lat"].to_numpy(), df["lon"].to_numpy())
    df = df.with_columns(x=pl.Series(x), y=pl.Series(y)).sort(["icao24", "t"])
    out = []
    for (icao,), part in df.group_by(["icao24"], maintain_order=True):
        t = part["t"].to_numpy()
        if len(t) < 2:
            continue
        grid = np.arange(np.ceil((t[0] - t0) / STEP_S), np.floor((t[-1] - t0) / STEP_S) + 1)
        tg = t0 + grid * STEP_S
        i = np.clip(np.searchsorted(t, tg, side="right"), 1, len(t) - 1)
        keep = t[i] - t[i - 1] <= MAX_GAP_S
        if not keep.any():
            continue
        pos = np.stack([np.interp(tg[keep], t, part[c].to_numpy()) for c in ("x", "y", "alt")], 1)
        out.append(Flight(str(icao), grid[keep].astype(np.int64), pos))
    return out


def _closest_approach(
    a: Flight, b: Flight, shift: int, sep_v_m: float
) -> tuple[float, int, int, int] | None:
    """Smallest horizontal distance while vertically close, with b moved by `shift` steps.

    Returns (distance_m, grid step, index in a, index in b).
    """
    _, ia, ib = np.intersect1d(a.k, b.k + shift, assume_unique=True, return_indices=True)
    close = np.abs(a.pos[ia, 2] - b.pos[ib, 2]) < sep_v_m
    if not close.any():
        return None
    ia, ib = ia[close], ib[close]
    d = np.hypot(*(a.pos[ia, :2] - b.pos[ib, :2]).T)
    m = int(np.argmin(d))
    return float(d[m]), int(a.k[ia[m]]), int(ia[m]), int(ib[m])


def _heading(f: Flight, i: int) -> float:
    d = f.pos[i, :2] - f.pos[max(i - 3, 0), :2]
    return float(np.degrees(np.arctan2(d[0], d[1])))


def find_pairs(
    flights: list[Flight],
    n_conflicts: int,
    n_near: int,
    rng: np.random.Generator,
    sep_v_m: float,
) -> list[tuple[int, int, int, float, int, float]]:
    """Choose disjoint pairs (a, b, shift in steps, distance_m, grid step, vertical_m)."""
    if not flights:
        return []
    history = int(HISTORY_S / STEP_S)
    pos = np.concatenate([f.pos for f in flights])
    fid = np.concatenate([np.full(len(f.k), n) for n, f in enumerate(flights)])
    idx = np.concatenate([np.arange(len(f.k)) for f in flights])
    high = pos[:, 2] >= MIN_ALT_M
    pos, fid, idx = pos[high], fid[high], idx[high]
    if not len(pos):
        return []

    # box query: half-size r horizontally, sep_v_m vertically once z is scaled
    r_max = NEAR_NM[1] * M_PER_NM
    scale = np.array([1.0, 1.0, r_max / sep_v_m])
    tree = cKDTree(pos * scale)

    wanted = {True: n_conflicts, False: n_near}
    bounds = {True: CONFLICT_NM, False: NEAR_NM}
    used: set[int] = set()
    pairs = []
    for n in rng.permutation(len(flights)):
        if not any(wanted.values()):
            break
        a = flights[n]
        if int(n) in used:
            continue
        samples = np.flatnonzero((a.pos[:, 2] >= MIN_ALT_M) & (a.k >= a.k[0] + history))
        if not len(samples):
            continue
        conflict = bool(rng.random() * (wanted[True] + wanted[False]) < wanted[True])
        lo, hi = (v * M_PER_NM for v in bounds[conflict])
        for _ in range(TRIES_PER_FLIGHT):
            i = int(rng.choice(samples))
            target = float(rng.uniform(lo, hi))
            near = tree.query_ball_point(a.pos[i] * scale, r=r_max, p=np.inf)
            cand = np.asarray(near, dtype=np.int64)
            if not len(cand):
                continue
            d = np.hypot(*(pos[cand, :2] - a.pos[i, :2]).T)
            cand = cand[(np.abs(d - target) < M_PER_NM) & (fid[cand] != n)]
            if not len(cand):
                continue
            c = int(rng.choice(cand))
            m, j = int(fid[c]), int(idx[c])
            if m in used:
                continue
            b = flights[m]
            shift = int(a.k[i] - b.k[j])
            found = _closest_approach(a, b, shift, sep_v_m)
            if found is None:
                continue
            dist, k, ia, ib = found
            if not lo <= dist <= hi or a.pos[ia, 2] < MIN_ALT_M:
                continue
            before = k - history
            if before < 0 or before not in a.k or before - shift not in b.k:
                continue
            angle = abs((_heading(a, ia) - _heading(b, ib) + 180.0) % 360.0 - 180.0)
            if angle < MIN_ANGLE_DEG:
                continue
            pairs.append((int(n), m, shift, dist, k, float(abs(a.pos[ia, 2] - b.pos[ib, 2]))))
            used |= {int(n), m}
            wanted[conflict] -= 1
            break
    return pairs


def shift_flights(df: pl.DataFrame, shifts: dict[str, float]) -> pl.DataFrame:
    """Move all reports of the given aircraft in time, onto the recorded polling instants.

    Reports moved outside the recording, or into a hole of it, are dropped.
    """
    times = df["batch_t"].unique().sort().to_numpy()
    moved = df.filter(pl.col("icao24").is_in(list(shifts)))
    dt = np.array([shifts[i] for i in moved["icao24"]], dtype=float)
    bt = moved["batch_t"].to_numpy() + dt
    new_bt = times[np.minimum(np.searchsorted(times, bt - 1e-6), len(times) - 1)]
    keep = (moved["t"].to_numpy() + dt >= times[0]) & (new_bt >= bt - 1e-6) & (new_bt - bt < 30.0)
    moved = moved.with_columns(
        batch_t=pl.Series(new_bt),
        t=pl.col("t") + pl.Series(dt),
        last_contact=pl.col("last_contact") + pl.Series(dt),
    ).filter(pl.Series(keep))
    moved = moved.unique(["icao24", "batch_t"], keep="last", maintain_order=True)
    rest = df.filter(~pl.col("icao24").is_in(list(shifts)))
    return pl.concat([rest, moved.select(list(SCHEMA))]).sort(["batch_t", "icao24"])


def inject_day(
    day: Path, out: Path, n_conflicts: int, n_near: int, seed: int = 42
) -> list[Injection]:
    """Write a copy of `day` with injected conflicts and near misses, plus truth.json."""
    params = DetectorParams()
    df = read_dir(day)
    times = df["batch_t"]
    t0, t_end = float(times.min()), float(times.max())  # type: ignore[arg-type]
    flights = flights_on_grid(df, t0)
    pairs = find_pairs(
        flights, n_conflicts, n_near, np.random.default_rng(seed), sep_v_m=params.sep_v_m
    )
    injected = [
        Injection(
            a=flights[n].icao24,
            b=flights[m].icao24,
            shift_s=shift * STEP_S,
            t_crossing=t0 + k * STEP_S,
            miss_nm=round(dist / M_PER_NM, 3),
            vertical_ft=round(dz / float(ft_to_m(1.0))),
            is_conflict=dist < params.sep_h_nm * M_PER_NM,
        )
        for n, m, shift, dist, k, dz in pairs
    ]
    result = shift_flights(df, {i.b: i.shift_s for i in injected})
    out.mkdir(parents=True, exist_ok=True)
    result.write_parquet(out / "injected.parquet", compression="zstd")
    truth = {
        "seed": seed,
        "source": str(day),
        "t0": t0,
        "t_end": t_end,
        "aircraft": len(flights),
        "injected": [vars(i) for i in injected],
    }
    (out / "truth.json").write_text(json.dumps(truth, indent=2))
    return injected
