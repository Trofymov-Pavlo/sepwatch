"""Kinematic baselines: constant velocity (SW-041) and constant turn rate (SW-042)."""

from __future__ import annotations

import numpy as np

from sepwatch.prediction.base import FloatArray, TrajectoryBatch, clip_altitude, current_states
from sepwatch.tracking.tracker import Track


class ConstantVelocityPredictor:
    """Straight-line extrapolation of the Kalman state: what many simple STCA systems do."""

    name = "cv"

    def predict(self, tracks: list[Track], t0: float, horizons: FloatArray) -> TrajectoryBatch:
        s = current_states(tracks, t0)
        h = np.asarray(horizons, dtype=float)
        pos = s[:, None, :3] + s[:, None, 3:] * h[None, :, None]
        return TrajectoryBatch([t.icao24 for t in tracks], t0, h, clip_altitude(pos))


def ctrv_positions(
    states: FloatArray, turn_deg_s: FloatArray, horizons: FloatArray, max_turn_s: float
) -> FloatArray:
    """Vectorized constant-turn-rate extrapolation.

    The turn is assumed to last at most `max_turn_s` seconds, after which the aircraft flies
    straight on its new heading (a turn does not go on for 10 minutes). Headings are measured
    clockwise from grid north: vx = v sin(theta), vy = v cos(theta).
    """
    h = np.asarray(horizons, dtype=float)[None, :]  # (1, H)
    x, y, z = states[:, 0:1], states[:, 1:2], states[:, 2:3]
    vx, vy, vz = states[:, 3:4], states[:, 4:5], states[:, 5:6]
    v = np.hypot(vx, vy)
    theta = np.arctan2(vx, vy)
    w = np.radians(turn_deg_s)[:, None]  # (N, 1)

    t_turn = np.minimum(h, max_turn_s)
    t_straight = h - t_turn
    turning = np.abs(w) > 1e-6
    w_safe = np.where(turning, w, 1.0)
    th_end = theta + w * t_turn
    # displacement during the turn (falls back to straight line when w ~ 0)
    dx_turn = np.where(turning, v / w_safe * (np.cos(theta) - np.cos(th_end)), vx * t_turn)
    dy_turn = np.where(turning, v / w_safe * (np.sin(th_end) - np.sin(theta)), vy * t_turn)
    dx = dx_turn + v * np.sin(th_end) * t_straight
    dy = dy_turn + v * np.cos(th_end) * t_straight
    pos = np.stack([x + dx, y + dy, z + vz * h], axis=-1)
    return clip_altitude(pos)


class ConstantTurnPredictor:
    """Constant speed and turn rate (CTRV), limited turn duration."""

    name = "ctrv"

    def __init__(self, max_turn_s: float = 60.0, min_turn_deg_s: float = 0.3) -> None:
        self.max_turn_s = max_turn_s
        self.min_turn = min_turn_deg_s

    def predict(self, tracks: list[Track], t0: float, horizons: FloatArray) -> TrajectoryBatch:
        s = current_states(tracks, t0)
        w = np.array([t.turn_rate_deg_s() for t in tracks], dtype=float)
        w = np.where(np.abs(w) < self.min_turn, 0.0, w)
        h = np.asarray(horizons, dtype=float)
        pos = ctrv_positions(s, w, h, self.max_turn_s) if tracks else np.zeros((0, len(h), 3))
        return TrajectoryBatch([t.icao24 for t in tracks], t0, h, pos)
