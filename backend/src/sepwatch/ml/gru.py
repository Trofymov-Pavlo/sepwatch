"""Offline replay of the small single-layer GRU, without a PyTorch runtime in the server."""

from pathlib import Path

import numpy as np
from scipy.special import expit

from sepwatch.ml.features import FEATURES, feature_matrix, positions_from_residuals
from sepwatch.prediction.base import (
    DEFAULT_HORIZONS,
    FloatArray,
    TrajectoryBatch,
    clip_altitude,
    current_states,
)
from sepwatch.tracking.tracker import Track


class GRUReplay:
    """Keep 120 seconds of causal inputs. Create a fresh instance for each replay day."""

    name = "gru"

    def __init__(self, path: Path) -> None:
        with np.load(path, allow_pickle=False) as data:
            self.weights = dict(data)
        if self.weights["features"].tolist() != FEATURES or not np.array_equal(
            self.weights["h"].ravel(), DEFAULT_HORIZONS
        ):
            raise ValueError("GRU input schema or horizons do not match")
        self.history: dict[float, dict[tuple[str, float], FloatArray]] = {}

    def residuals(self, x: FloatArray) -> FloatArray:
        """Same reset, update and candidate gates as torch.nn.GRU (batch first)."""
        w = self.weights
        inputs = (x - w["mean"]) / w["scale"]
        hidden = np.zeros((len(x), w["head.weight"].shape[1]))
        for step in inputs.swapaxes(0, 1):
            ir, iz, inn = np.split(step @ w["gru.weight_ih_l0"].T + w["gru.bias_ih_l0"], 3, 1)
            hr, hz, hn = np.split(hidden @ w["gru.weight_hh_l0"].T + w["gru.bias_hh_l0"], 3, 1)
            candidate = np.tanh(inn + expit(ir + hr) * hn)
            hidden = candidate + expit(iz + hz) * (hidden - candidate)
        out: FloatArray = hidden @ w["head.weight"].T + w["head.bias"]
        return np.asarray(out.reshape(len(x), len(DEFAULT_HORIZONS), 3) * w["h"], dtype=float)

    def sequences(self, tracks: list[Track], t0: float) -> FloatArray:
        self.history = {t: f for t, f in self.history.items() if t0 - 120 <= t < t0}
        keys = [(tr.icao24, tr.first_seen) for tr in tracks]
        current = feature_matrix(tracks, t0)
        self.history[t0] = dict(zip(keys, current, strict=True))
        x = np.empty((len(keys), 5, len(FEATURES)))
        for i, key in enumerate(keys):
            x[i, 4] = current[i]
            for j in range(3, -1, -1):
                previous = self.history.get(t0 - 30 * (4 - j), {}).get(key)
                if previous is None:
                    x[i, : j + 1] = x[i, j + 1]
                    break
                x[i, j] = previous
        return x

    def predict(self, tracks: list[Track], t0: float, horizons: FloatArray) -> TrajectoryBatch:
        x = self.sequences(tracks, t0)
        if not tracks:
            return TrajectoryBatch([], t0, horizons, np.zeros((0, len(horizons), 3)))
        pos, along = positions_from_residuals(
            current_states(tracks, t0), self.residuals(x), DEFAULT_HORIZONS, horizons
        )
        return TrajectoryBatch(
            [tr.icao24 for tr in tracks], t0, horizons, clip_altitude(pos), along=along
        )
