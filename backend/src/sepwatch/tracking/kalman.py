"""Constant-velocity 3D Kalman filter (SW-030).

State: [x, y, z, vx, vy, vz] in the LV95 plane (meters, m/s). ADS-B gives both position and
velocity (ground speed, track, vertical rate), so we measure the full state when available and
only the position otherwise. Process noise uses the continuous white-noise acceleration model.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

Vec = NDArray[np.float64]
Mat = NDArray[np.float64]

I3 = np.eye(3)
Z3 = np.zeros((3, 3))
H_POS = np.hstack([I3, Z3])
H_FULL = np.eye(6)


@dataclass(frozen=True)
class KalmanParams:
    q_horizontal: float = 4.0  # m^2/s^3, acceleration noise density (turns are ~1-10 m/s^2)
    q_vertical: float = 1.0
    sigma_pos_h: float = 30.0  # m, ADS-B NACp ~ 8-9
    sigma_pos_v: float = 15.0  # m, 25 ft baro quantization
    sigma_vel_h: float = 2.0  # m/s
    sigma_vel_v: float = 1.0  # m/s

    def r_pos(self) -> Mat:
        return np.diag([self.sigma_pos_h**2, self.sigma_pos_h**2, self.sigma_pos_v**2])

    def r_full(self) -> Mat:
        h, v = self.sigma_vel_h**2, self.sigma_vel_v**2
        return np.diag([*np.diag(self.r_pos()), h, h, v])


def transition(dt: float) -> Mat:
    f = np.eye(6)
    f[0:3, 3:6] = I3 * dt
    return f


def process_noise(dt: float, p: KalmanParams) -> Mat:
    q = np.diag([p.q_horizontal, p.q_horizontal, p.q_vertical])
    return np.block([[q * dt**3 / 3, q * dt**2 / 2], [q * dt**2 / 2, q * dt]])


class KalmanCV:
    def __init__(self, x0: Vec, p: KalmanParams | None = None) -> None:
        self.params = p or KalmanParams()
        self.x: Vec = np.asarray(x0, dtype=float).copy()
        self.P: Mat = np.diag(
            [
                self.params.sigma_pos_h**2,
                self.params.sigma_pos_h**2,
                self.params.sigma_pos_v**2,
                50.0**2,  # velocity unknown until measured
                50.0**2,
                10.0**2,
            ]
        )

    def predict(self, dt: float) -> None:
        if dt <= 0:
            return
        f = transition(dt)
        self.x = f @ self.x
        self.P = f @ self.P @ f.T + process_noise(dt, self.params)

    def update(self, z: Vec) -> None:
        """z is either a position (3,) or a full state (6,) measurement."""
        z = np.asarray(z, dtype=float)
        if z.shape == (3,):
            h, r = H_POS, self.params.r_pos()
        else:
            h, r = H_FULL, self.params.r_full()
        y = z - h @ self.x
        s = h @ self.P @ h.T + r
        k = np.linalg.solve(s, h @ self.P).T  # = P H^T S^-1 (S symmetric)
        self.x = self.x + k @ y
        self.P = (np.eye(6) - k @ h) @ self.P
        self.P = (self.P + self.P.T) / 2  # keep symmetric

    def state_at(self, dt: float) -> Vec:
        """Extrapolated state dt seconds after the filter time, without changing the filter."""
        # This is the hot path for prediction. Only position changes under CV.
        out = self.x.copy()
        if dt > 0.0:
            out[:3] += dt * self.x[3:]
        return out
