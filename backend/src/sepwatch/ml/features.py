"""Features of a track at time t0, shared by the dataset builder and the online predictor
(SW-090, SW-093): the same code runs offline and online, so there is no training/serving skew.

Residual targets are expressed in the aircraft frame (along-track, cross-track to the right,
vertical), which makes the model independent of the direction of flight.
"""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray

from sepwatch.geo.reference import APT_XY
from sepwatch.tracking.tracker import Track

FloatArray = NDArray[np.float64]

FEATURES = [
    "gs",
    "vz",
    "alt",
    "turn_rate",
    "dhdg_30",
    "dhdg_60",
    "dhdg_120",
    "dgs_60",
    "dgs_120",
    "dvz_60",
    "vz_mean_120",
    "hist_s",
    "x_km",
    "y_km",
    "hdg_sin",
    "hdg_cos",
    "apt_dist_km",
    "apt_rel_sin",
    "apt_rel_cos",
    "alt_above_apt",
]
X_REF, Y_REF = 2_600_000.0, 1_200_000.0
_APTS = tuple(APT_XY.values())


def _wrap_deg(a: float) -> float:
    return (a + 180.0) % 360.0 - 180.0


def _heading(vx: float, vy: float) -> float:
    return math.degrees(math.atan2(vx, vy))


def _past(hist: list[tuple[float, ...]], t: float) -> tuple[float, ...]:
    """History entry closest to time t (the oldest one if t is before the history)."""
    for h in reversed(hist):
        if h[0] <= t:
            return h
    return hist[0]


def track_features(tr: Track, t0: float) -> list[float]:
    s = tr.state_at(t0)
    x, y, z, vx, vy, vz = (float(v) for v in s)
    gs = math.hypot(vx, vy)
    hdg = _heading(vx, vy)
    hist = list(tr.history)
    feats: dict[str, float] = {"gs": gs, "vz": vz, "alt": z, "turn_rate": tr.turn_rate_deg_s()}
    for dt in (30, 60, 120):
        p = _past(hist, tr.t - dt)
        feats[f"dhdg_{dt}"] = _wrap_deg(hdg - _heading(p[4], p[5]))
        if dt in (60, 120):
            feats[f"dgs_{dt}"] = gs - math.hypot(p[4], p[5])
        if dt == 60:
            feats["dvz_60"] = vz - p[6]
        if dt == 120:
            span = max(tr.t - p[0], 1.0)
            feats["vz_mean_120"] = (hist[-1][3] - p[3]) / span
    feats["hist_s"] = min(tr.t - hist[0][0], 300.0)
    feats["x_km"] = (x - X_REF) / 1000.0
    feats["y_km"] = (y - Y_REF) / 1000.0
    feats["hdg_sin"] = math.sin(math.radians(hdg))
    feats["hdg_cos"] = math.cos(math.radians(hdg))
    # Avoid allocating several arrays per track for just two reference airports.
    ax, ay, elevation = min(_APTS, key=lambda a: math.hypot(a[0] - x, a[1] - y))
    rel = math.radians(_wrap_deg(_heading(ax - x, ay - y) - hdg))
    feats["apt_dist_km"] = math.hypot(ax - x, ay - y) / 1000.0
    feats["apt_rel_sin"] = math.sin(rel)
    feats["apt_rel_cos"] = math.cos(rel)
    feats["alt_above_apt"] = z - elevation
    return [feats[f] for f in FEATURES]


def feature_matrix(tracks: list[Track], t0: float) -> FloatArray:
    if not tracks:
        return np.zeros((0, len(FEATURES)))
    return np.array([track_features(t, t0) for t in tracks], dtype=float)


def frames(vel: FloatArray) -> tuple[FloatArray, FloatArray]:
    """Unit along-track and right-hand cross-track vectors (N, 2) from velocities (N, >=2)."""
    v = np.hypot(vel[:, 0], vel[:, 1])
    v = np.where(v < 1.0, 1.0, v)
    u = np.stack([vel[:, 0] / v, vel[:, 1] / v], axis=1)
    right = np.stack([u[:, 1], -u[:, 0]], axis=1)
    return u, right


def to_frame(d_xy: FloatArray, u: FloatArray, right: FloatArray) -> tuple[FloatArray, FloatArray]:
    """Project horizontal vectors (N, ..., 2) on the aircraft frame -> (along, cross)."""
    ux, uy = u[:, 0], u[:, 1]
    rx, ry = right[:, 0], right[:, 1]
    shape = (-1,) + (1,) * (d_xy.ndim - 2)
    along = d_xy[..., 0] * ux.reshape(shape) + d_xy[..., 1] * uy.reshape(shape)
    cross = d_xy[..., 0] * rx.reshape(shape) + d_xy[..., 1] * ry.reshape(shape)
    return along, cross


def interpolate_horizons(values: FloatArray, grid: FloatArray, h: FloatArray) -> FloatArray:
    """Linear interpolation along axis 1 of (N, Hm, 3) values given at grid, with value 0 at 0."""
    g = np.concatenate([[0.0], grid])
    v = np.concatenate([np.zeros((values.shape[0], 1, 3)), values], axis=1)
    idx = np.clip(np.searchsorted(g, h, side="right") - 1, 0, len(g) - 2)
    w = np.clip((h - g[idx]) / (g[idx + 1] - g[idx]), 0.0, 1.0)
    out: FloatArray = v[:, idx] * (1 - w)[None, :, None] + v[:, idx + 1] * w[None, :, None]
    return out


def positions_from_residuals(
    s: FloatArray, res_m: FloatArray, grid: FloatArray, h: FloatArray
) -> tuple[FloatArray, FloatArray]:
    """Rotate aircraft-frame residuals into LV95 and add the linear prediction."""
    # residuals at the model horizons, interpolated to the requested ones (residual(0) = 0)
    res = interpolate_horizons(res_m, grid, h)
    u, right = frames(s[:, 3:5])
    dx = res[..., 0] * u[:, 0:1] + res[..., 1] * right[:, 0:1]
    dy = res[..., 0] * u[:, 1:2] + res[..., 1] * right[:, 1:2]
    cv = s[:, None, :3] + s[:, None, 3:] * h[None, :, None]
    pos = cv + np.stack([dx, dy, res[..., 2]], axis=-1)
    return pos, u
