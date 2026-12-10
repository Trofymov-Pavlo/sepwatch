"""Predictor interface (SW-040)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from sepwatch.tracking.tracker import Track

FloatArray = NDArray[np.float64]

MAX_ALT_M = 13_716.0  # FL450
DEFAULT_HORIZONS = np.array([15, 30, 60, 90, 120, 180, 240, 300, 420, 600], dtype=float)


@dataclass
class TrajectoryBatch:
    """Predicted positions for N tracks at H horizons (seconds after t0), LV95 meters."""

    ids: list[str]
    t0: float
    horizons: FloatArray  # (H,)
    pos: FloatArray  # (N, H, 3)
    sigma: FloatArray | None = None  # (N, H, 3) one-sigma uncertainty, if the model has one

    def __post_init__(self) -> None:
        n, h = len(self.ids), len(self.horizons)
        if self.pos.shape != (n, h, 3):
            raise ValueError(f"pos shape {self.pos.shape} != {(n, h, 3)}")
        if self.sigma is not None and self.sigma.shape != self.pos.shape:
            raise ValueError("sigma shape must match pos")


class Predictor(Protocol):
    name: str

    def predict(self, tracks: list[Track], t0: float, horizons: FloatArray) -> TrajectoryBatch: ...


def current_states(tracks: list[Track], t0: float) -> FloatArray:
    """(N, 6) Kalman states extrapolated to t0."""
    if not tracks:
        return np.zeros((0, 6))
    return np.stack([t.state_at(t0) for t in tracks])


def clip_altitude(pos: FloatArray) -> FloatArray:
    pos[..., 2] = np.clip(pos[..., 2], 0.0, MAX_ALT_M)
    return pos
