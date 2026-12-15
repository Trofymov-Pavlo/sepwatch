"""Conflict detection: spatial pre-filter (SW-051), exact CPA / loss of separation on
piecewise-linear predicted trajectories (SW-050), STCA / MTCD classification (SW-052).

Predicted trajectories are sampled at times tau_0=0 < tau_1 < ... < tau_K. Between two samples
both aircraft move in straight lines, so the relative position is linear in time and we can
solve exactly, per segment, when the horizontal distance is below S (a quadratic inequality)
and when the vertical separation is below V (a linear one). A loss of separation (LoS) is when
both hold at the same time.

Conflict probability (SW-055): when the predictor gives an uncertainty (sigma in the aircraft
frame), each candidate pair is replayed with Monte-Carlo samples of both trajectories and the
probability is the share of samples with a loss of separation. A sample shifts a trajectory by
z * sigma(h) with one draw z per aircraft and axis for all horizons: prediction errors are
strongly correlated in time (an unexpected turn keeps pushing the aircraft the same way).
Draws are fixed at construction (common random numbers), so replays stay deterministic.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy.spatial import cKDTree
from scipy.stats import norm

from sepwatch.geo.units import M_PER_NM, ft_to_m, m_to_ft
from sepwatch.geo.zones import ZoneMap
from sepwatch.models import AlertLevel
from sepwatch.prediction.base import TrajectoryBatch

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
INF = np.inf
MC_CHUNK = 128  # pairs per Monte-Carlo batch
SCREEN_CHUNK = 8192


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
    # Probabilistic mode: alert when P(conflict) >= threshold (None: nominal trajectory only).
    probability_threshold: float | None = None
    mc_samples: int = 200
    # Monte-Carlo trajectories are compared at this step only: between the model horizons
    # (15, 30, 60, 90 s...) the predicted tracks are straight lines anyway.
    mc_step_s: float = 30.0
    # Zones with their own horizontal minimum (SW-056). The minimum of a pair is the one that
    # applies where the predicted closest approach takes place; sep_h_nm elsewhere.
    zones: ZoneMap | None = None

    @property
    def sep_h_m(self) -> float:
        return self.sep_h_nm * M_PER_NM

    @property
    def sep_h_max_m(self) -> float:
        """Largest minimum that can apply anywhere: the spatial pre-filter must be safe for it."""
        zone_max = 0.0 if self.zones is None else self.zones.max_sep_h_nm
        return max(self.sep_h_nm, zone_max) * M_PER_NM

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
    sep_h_nm: float = 5.0  # horizontal minimum that applied to this pair (zones, SW-056)

    @property
    def key(self) -> tuple[str, str]:
        return (self.a, self.b)


def candidate_pairs(
    pos: FloatArray, times: FloatArray, sep_h_m: float, margin: FloatArray | None = None
) -> IntArray:
    """Pairs (i, j), i < j, that come within sep_h + margin at some sample time.

    The margin covers what can happen between two samples: each aircraft moves at most
    vmax * dt / 2 from the nearest sample, so a pair farther than sep + vmax * dt at both ends
    of a segment cannot violate in between. An extra margin per sample time can be given
    (uncertainty of the predicted positions).
    """
    n = pos.shape[0]
    if n < 2:
        return np.zeros((0, 2), dtype=np.int64)
    dt = float(np.max(np.diff(times))) if len(times) > 1 else 0.0
    step = np.linalg.norm(np.diff(pos[:, :, :2], axis=1), axis=-1)  # (N, K-1)
    vmax = float(np.max(step)) / dt if dt > 0 and step.size else 0.0
    radius = sep_h_m + vmax * dt
    codes = []
    for k in range(pos.shape[1]):
        r = radius + (0.0 if margin is None else float(margin[k]))
        ij = cKDTree(pos[:, k, :2]).query_pairs(r, output_type="ndarray")
        codes.append(ij[:, 0].astype(np.int64) * n + ij[:, 1])
    u = np.unique(np.concatenate(codes))
    out: IntArray = np.stack([u // n, u % n], axis=1)
    return out


def _segment_los_start(
    d0: FloatArray, d1: FloatArray, dur: FloatArray, s_h: float | FloatArray, s_v: float
) -> FloatArray:
    """Earliest time in [0, dur] where |dh| < s_h and |dz| < s_v, else +inf. Shapes (P, K-1).

    s_h is a scalar or one value per row, shape (P, 1)."""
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


def _first_los(
    rel: FloatArray, times: FloatArray, s_h: float | FloatArray, s_v: float
) -> FloatArray:
    """Earliest loss of separation (s from t0, +inf if none) for relative tracks (..., K, 3).

    s_h is a scalar or an array that broadcasts to the leading shape of rel."""
    shape = rel.shape[:-2]
    r = rel.reshape(-1, *rel.shape[-2:])
    s = np.broadcast_to(np.asarray(s_h, dtype=float), shape).reshape(-1, 1)
    los = _segment_los_start(r[:, :-1], r[:, 1:], np.diff(times), s, s_v)
    out: FloatArray = np.min(los + times[None, :-1], axis=1).reshape(shape)
    return out


def _sample_offsets(sigma: FloatArray, along: FloatArray, z: FloatArray) -> FloatArray:
    """LV95 offsets (P, M, K, 3) for sigma (P, K, 3), along (P, 2) and draws z (M, 3)."""
    d = sigma[:, None, :, :] * z[None, :, None, :]  # along, cross, vertical
    ux, uy = along[:, 0, None, None], along[:, 1, None, None]
    # right-hand cross-track vector is (uy, -ux)
    dx = d[..., 0] * ux + d[..., 1] * uy
    dy = d[..., 0] * uy - d[..., 1] * ux
    return np.stack([dx, dy, d[..., 2]], axis=-1)


class ConflictDetector:
    def __init__(self, params: DetectorParams | None = None, seed: int = 0) -> None:
        self.params = params or DetectorParams()
        rng = np.random.default_rng(seed)
        m = self.params.mc_samples
        self._z = rng.standard_normal((2, m, 3))

    def probability(
        self, traj: TrajectoryBatch, i: IntArray, j: IntArray, sep_h_m: FloatArray | None = None
    ) -> tuple[FloatArray, FloatArray]:
        """P(loss of separation within the MTCD horizon) for pairs (i, j), and the median
        time of loss of separation over the samples that have one (+inf if none).

        sep_h_m: horizontal minimum of each pair (default: the global one)."""
        if sep_h_m is None:
            sep_h_m = np.full(len(i), self.params.sep_h_m)
        if len(i) > MC_CHUNK:  # bound the memory: (chunk, samples, times, 3) arrays
            parts = [
                self.probability(
                    traj, i[c : c + MC_CHUNK], j[c : c + MC_CHUNK], sep_h_m[c : c + MC_CHUNK]
                )
                for c in range(0, len(i), MC_CHUNK)
            ]
            return np.concatenate([a for a, _ in parts]), np.concatenate([b for _, b in parts])
        p = self.params
        assert traj.sigma is not None and traj.along is not None
        if len(i) == 0:
            return np.zeros(0), np.zeros(0)
        times = traj.horizons
        k = np.flatnonzero(np.isclose(np.mod(times + 1e-6, p.mc_step_s), 1e-6, atol=1e-3))
        if k[-1] != len(times) - 1:
            k = np.append(k, len(times) - 1)
        pos, sig = traj.pos[:, k], traj.sigma[:, k]
        rel = (pos[j] - pos[i])[:, None]  # (P, 1, K, 3)
        off_a = _sample_offsets(sig[i], traj.along[i], self._z[0])
        off_b = _sample_offsets(sig[j], traj.along[j], self._z[1])
        t = _first_los(rel + off_b - off_a, times[k], sep_h_m[:, None], p.sep_v_m)  # (P, M)
        t = np.where(t <= p.mtcd_horizon_s, t, INF)
        n_hit = np.sum(np.isfinite(t), axis=1)
        prob = n_hit / t.shape[1]
        t_sorted = np.sort(t, axis=1)  # hits first
        t_med = np.where(n_hit > 0, t_sorted[np.arange(len(i)), np.maximum(n_hit - 1, 0) // 2], INF)
        return prob, t_med

    def _z_cut(self) -> float:
        """How many relative sigmas outside the minima a pair can stay and still reach the
        alert threshold. The Monte-Carlo draws are shared by all horizons, so the probability
        is close to a Gaussian tail at the most critical time; 0.5 sigma of safety margin is
        added for the 2D geometry and the max(along, cross) approximation."""
        th = self.params.probability_threshold or 0.01
        return float(norm.ppf(1.0 - th / 4.0)) + 0.5

    def _pair_sep_h(self, traj: TrajectoryBatch, pairs: IntArray) -> FloatArray:
        """Horizontal minimum (m) of each pair: the one of the zone in which the nominal
        closest approach takes place (the global minimum when there are no zones)."""
        p = self.params
        if p.zones is None:
            return np.full(len(pairs), p.sep_h_m)
        i, j = pairs[:, 0], pairs[:, 1]
        rel = traj.pos[j] - traj.pos[i]
        dur = np.diff(traj.horizons)
        s_cpa, d_cpa = _segment_cpa(rel[:, :-1], rel[:, 1:], dur)
        rows = np.arange(len(pairs))
        k = np.argmin(d_cpa, axis=1)
        frac = (s_cpa[rows, k] / dur[k])[:, None]
        mid = [
            traj.pos[n, k, :2] + (traj.pos[n, k + 1, :2] - traj.pos[n, k, :2]) * frac
            for n in (i, j)
        ]
        return p.zones.sep_h_nm_at((mid[0] + mid[1]) / 2, p.sep_h_nm) * M_PER_NM

    def _screen(
        self, traj: TrajectoryBatch, pairs: IntArray, sep_h_m: FloatArray
    ) -> NDArray[np.bool_]:
        """Mask of the pairs that do not stay too many relative sigmas outside the minima."""
        assert traj.sigma is not None
        if len(pairs) > SCREEN_CHUNK:
            return np.concatenate(
                [
                    self._screen(traj, pairs[c : c + SCREEN_CHUNK], sep_h_m[c : c + SCREEN_CHUNK])
                    for c in range(0, len(pairs), SCREEN_CHUNK)
                ]
            )
        i, j = pairs[:, 0], pairs[:, 1]
        rel = traj.pos[j] - traj.pos[i]  # (P, K, 3)
        sh = np.max(traj.sigma[..., :2], axis=-1)
        s_h = np.sqrt(sh[i] ** 2 + sh[j] ** 2) + 1.0
        s_v = np.sqrt(traj.sigma[i, :, 2] ** 2 + traj.sigma[j, :, 2] ** 2) + 1.0
        # lower bounds of the distances on each segment: every point of a segment of length L
        # is within L / 2 of one of its ends
        dh = np.hypot(rel[..., 0], rel[..., 1])
        dv = np.abs(rel[..., 2])
        step = np.diff(rel, axis=1)
        dh_min = np.minimum(dh[:, :-1], dh[:, 1:]) - np.hypot(step[..., 0], step[..., 1]) / 2
        dv_min = np.minimum(dv[:, :-1], dv[:, 1:]) - np.abs(step[..., 2]) / 2
        s_h_seg = np.maximum(s_h[:, :-1], s_h[:, 1:])
        s_v_seg = np.maximum(s_v[:, :-1], s_v[:, 1:])
        zh = (dh_min - sep_h_m[:, None]) / s_h_seg
        zv = (dv_min - self.params.sep_v_m) / s_v_seg
        z = self._z_cut()
        close: NDArray[np.bool_] = np.any((zh < z) & (zv < z), axis=1)
        return close

    def sample_times(self, step_s: float = 10.0) -> FloatArray:
        return np.arange(0.0, self.params.mtcd_horizon_s + step_s / 2, step_s)

    def detect(self, traj: TrajectoryBatch) -> list[ConflictCandidate]:
        p = self.params
        times = traj.horizons
        if times[0] != 0.0:
            raise ValueError("trajectories must start at horizon 0 (current position)")
        probabilistic = traj.sigma is not None and p.probability_threshold is not None
        margin = None
        if probabilistic and len(traj.ids):
            assert traj.sigma is not None
            # pairs whose nominal tracks stay farther apart can still conflict in the samples:
            # z_cut relative sigmas of the most uncertain aircraft at each sample time
            margin = self._z_cut() * np.sqrt(2) * np.max(traj.sigma[..., :2], axis=(0, 2))
        pairs = candidate_pairs(traj.pos, times, p.sep_h_max_m, margin)
        if len(pairs) == 0:
            return []
        sep_h = self._pair_sep_h(traj, pairs)  # (P,) meters
        if probabilistic:
            close = self._screen(traj, pairs, sep_h)
            pairs, sep_h = pairs[close], sep_h[close]
        if len(pairs) == 0:
            return []
        i, j = pairs[:, 0], pairs[:, 1]
        rel = traj.pos[j] - traj.pos[i]  # (P, K, 3)
        d0, d1 = rel[:, :-1], rel[:, 1:]
        dur = np.diff(times)

        los = _segment_los_start(d0, d1, dur, sep_h[:, None], p.sep_v_m)  # (P, K-1)
        t_los = np.min(los + times[None, :-1], axis=1)
        nominal = np.isfinite(t_los) & (t_los <= p.mtcd_horizon_s)
        prob: FloatArray | None = None
        if probabilistic:
            assert p.probability_threshold is not None
            prob, t_med = self.probability(traj, i, j, sep_h)
            keep = prob >= p.probability_threshold
            t_los = np.where(nominal, t_los, t_med)  # conflict only in the samples
        else:
            keep = nominal
            if traj.sigma is not None and np.any(keep):  # probability shown, not used
                prob = np.full(len(pairs), np.nan)
                prob[keep] = self.probability(traj, i[keep], j[keep], sep_h[keep])[0]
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
                    probability=None if prob is None else float(prob[r]),
                    sep_h_nm=float(sep_h[r] / M_PER_NM),
                )
            )
        out.sort(key=lambda c: c.t_los)
        return out
