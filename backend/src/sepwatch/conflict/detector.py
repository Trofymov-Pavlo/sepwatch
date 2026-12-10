"""Conflict detection: spatial pre-filter (SW-051), exact CPA / loss of separation on
piecewise-linear predicted trajectories (SW-050), STCA / MTCD classification (SW-052).

Predicted trajectories are sampled at times tau_0=0 < tau_1 < ... < tau_K. Between two samples
both aircraft move in straight lines, so the relative position is linear in time and we can
solve exactly, per segment, when the horizontal distance is below S (a quadratic inequality)
and when the vertical separation is below V (a linear one). A loss of separation (LoS) is when
both hold at the same time.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy.spatial import cKDTree

from sepwatch.geo.units import M_PER_NM, ft_to_m, m_to_ft
from sepwatch.models import AlertLevel
from sepwatch.prediction.base import TrajectoryBatch

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
INF = np.inf


@dataclass(frozen=True)
class DetectorParams:
    sep_h_nm: float = 5.0
    sep_v_ft: float = 1000.0
    # Adjacent flight levels are exactly 1000 ft apart and baro altitude is reported in 25 ft
    # steps, so a strict "< 1000 ft" test would alert on every legal level crossing. Like
    # operational STCA systems we use a slightly lower effective vertical threshold.
    vertical_tolerance_ft: float = 200.0
    stca_horizon_s: float = 120.0
    mtcd_horizon_s: float = 600.0

    @property
    def sep_h_m(self) -> float:
        return self.sep_h_nm * M_PER_NM

    @property
    def sep_v_m(self) -> float:
        return float(ft_to_m(self.sep_v_ft - self.vertical_tolerance_ft))


@dataclass(frozen=True)
class ConflictCandidate:
    a: str  # icao24, a < b
    b: str
    level: AlertLevel
    t_los: float  # seconds from t0 until loss of separation (0 = already lost)
    t_cpa: float  # seconds from t0 to the closest horizontal approach
    d_h_min_nm: float  # predicted minimum horizontal distance
    d_v_cpa_ft: float  # vertical separation at the CPA
    d_h_now_nm: float
    d_v_now_ft: float
    cpa_a: tuple[float, float, float]  # LV95 position of a at t_cpa
    cpa_b: tuple[float, float, float]
    probability: float | None = None

    @property
    def key(self) -> tuple[str, str]:
        return (self.a, self.b)


def candidate_pairs(pos: FloatArray, times: FloatArray, sep_h_m: float) -> IntArray:
    """Pairs (i, j), i < j, that come within sep_h + margin at some sample time.

    The margin covers what can happen between two samples: each aircraft moves at most
    vmax * dt / 2 from the nearest sample, so a pair farther than sep + vmax * dt at both ends
    of a segment cannot violate in between.
    """
    n = pos.shape[0]
    if n < 2:
        return np.zeros((0, 2), dtype=np.int64)
    dt = float(np.max(np.diff(times))) if len(times) > 1 else 0.0
    step = np.linalg.norm(np.diff(pos[:, :, :2], axis=1), axis=-1)  # (N, K-1)
    vmax = float(np.max(step)) / dt if dt > 0 and step.size else 0.0
    radius = sep_h_m + vmax * dt
    pairs: set[tuple[int, int]] = set()
    for k in range(pos.shape[1]):
        tree = cKDTree(pos[:, k, :2])
        pairs |= tree.query_pairs(radius)
    if not pairs:
        return np.zeros((0, 2), dtype=np.int64)
    return np.array(sorted(pairs), dtype=np.int64)


def _segment_los_start(
    d0: FloatArray, d1: FloatArray, dur: FloatArray, s_h: float, s_v: float
) -> FloatArray:
    """Earliest time in [0, dur] where |dh| < s_h and |dz| < s_v, else +inf. Shapes (P, K-1)."""
    e = (d1 - d0) / dur[None, :, None]
    # horizontal: a s^2 + b s + c < 0
    a = e[..., 0] ** 2 + e[..., 1] ** 2
    b = 2 * (d0[..., 0] * e[..., 0] + d0[..., 1] * e[..., 1])
    c = d0[..., 0] ** 2 + d0[..., 1] ** 2 - s_h**2
    disc = b**2 - 4 * a * c
    with np.errstate(divide="ignore", invalid="ignore"):
        sq = np.sqrt(np.maximum(disc, 0.0))
        h_lo = np.where(a > 1e-12, (-b - sq) / (2 * a), np.where(c < 0, -INF, INF))
        h_hi = np.where(a > 1e-12, (-b + sq) / (2 * a), np.where(c < 0, INF, -INF))
    no_h = (a > 1e-12) & (disc <= 0)
    h_lo = np.where(no_h, INF, h_lo)
    h_hi = np.where(no_h, -INF, h_hi)
    # vertical: -s_v < dz + ez s < s_v
    dz, ez = d0[..., 2], e[..., 2]
    with np.errstate(divide="ignore", invalid="ignore"):
        r1 = (-s_v - dz) / ez
        r2 = (s_v - dz) / ez
    moving = np.abs(ez) > 1e-12
    v_lo = np.where(moving, np.minimum(r1, r2), np.where(np.abs(dz) < s_v, -INF, INF))
    v_hi = np.where(moving, np.maximum(r1, r2), np.where(np.abs(dz) < s_v, INF, -INF))
    lo = np.maximum.reduce([h_lo, v_lo, np.zeros_like(h_lo)])
    hi = np.minimum.reduce([h_hi, v_hi, np.broadcast_to(dur, h_lo.shape)])
    out: FloatArray = np.where(lo <= hi, lo, INF)
    return out


def _segment_cpa(d0: FloatArray, d1: FloatArray, dur: FloatArray) -> tuple[FloatArray, FloatArray]:
    """Per segment: time in [0, dur] of minimum horizontal distance, and that distance."""
    e = (d1 - d0)[..., :2] / dur[None, :, None]
    a = np.sum(e**2, axis=-1)
    b = np.sum(d0[..., :2] * e, axis=-1)
    with np.errstate(divide="ignore", invalid="ignore"):
        s = np.where(a > 1e-12, -b / a, 0.0)
    s = np.clip(s, 0.0, dur[None, :])
    p = d0[..., :2] + e * s[..., None]
    return s, np.hypot(p[..., 0], p[..., 1])


class ConflictDetector:
    def __init__(self, params: DetectorParams | None = None) -> None:
        self.params = params or DetectorParams()

    def sample_times(self, step_s: float = 10.0) -> FloatArray:
        return np.arange(0.0, self.params.mtcd_horizon_s + step_s / 2, step_s)

    def detect(self, traj: TrajectoryBatch) -> list[ConflictCandidate]:
        p = self.params
        times = traj.horizons
        if times[0] != 0.0:
            raise ValueError("trajectories must start at horizon 0 (current position)")
        pairs = candidate_pairs(traj.pos, times, p.sep_h_m)
        if len(pairs) == 0:
            return []
        i, j = pairs[:, 0], pairs[:, 1]
        rel = traj.pos[j] - traj.pos[i]  # (P, K, 3)
        d0, d1 = rel[:, :-1], rel[:, 1:]
        dur = np.diff(times)

        los = _segment_los_start(d0, d1, dur, p.sep_h_m, p.sep_v_m)  # (P, K-1)
        t_los = np.min(los + times[None, :-1], axis=1)
        keep = np.isfinite(t_los) & (t_los <= p.mtcd_horizon_s)
        if not np.any(keep):
            return []

        s_cpa, d_cpa = _segment_cpa(d0, d1, dur)
        k_best = np.argmin(d_cpa, axis=1)
        rows = np.arange(len(pairs))
        s_best = s_cpa[rows, k_best]
        t_cpa = times[k_best] + s_best
        frac = (s_best / dur[k_best])[:, None]
        pa = traj.pos[i, k_best] + (traj.pos[i, k_best + 1] - traj.pos[i, k_best]) * frac
        pb = traj.pos[j, k_best] + (traj.pos[j, k_best + 1] - traj.pos[j, k_best]) * frac

        out: list[ConflictCandidate] = []
        for r in np.flatnonzero(keep):
            ia, ib = traj.ids[i[r]], traj.ids[j[r]]
            swap = ia > ib
            a_pos, b_pos = (pb[r], pa[r]) if swap else (pa[r], pb[r])
            out.append(
                ConflictCandidate(
                    a=min(ia, ib),
                    b=max(ia, ib),
                    level=AlertLevel.STCA if t_los[r] <= p.stca_horizon_s else AlertLevel.MTCD,
                    t_los=float(t_los[r]),
                    t_cpa=float(t_cpa[r]),
                    d_h_min_nm=float(d_cpa[r, k_best[r]] / M_PER_NM),
                    d_v_cpa_ft=float(m_to_ft(abs(pb[r, 2] - pa[r, 2]))),
                    d_h_now_nm=float(np.hypot(*rel[r, 0, :2]) / M_PER_NM),
                    d_v_now_ft=float(m_to_ft(abs(rel[r, 0, 2]))),
                    cpa_a=(float(a_pos[0]), float(a_pos[1]), float(a_pos[2])),
                    cpa_b=(float(b_pos[0]), float(b_pos[1]), float(b_pos[2])),
                )
            )
        out.sort(key=lambda c: c.t_los)
        return out
