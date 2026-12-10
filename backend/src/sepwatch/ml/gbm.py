"""LightGBM trajectory model (SW-092) and its online predictor (SW-093).

Three regressors (along-track, cross-track, vertical residual) take the track features plus the
horizon as input. Predicting the residual with respect to the constant-velocity extrapolation
keeps the problem small and makes the baseline the natural fallback (residual = 0).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import lightgbm as lgb
import numpy as np
import polars as pl

from sepwatch.ml.features import FEATURES, feature_matrix, frames
from sepwatch.prediction.base import FloatArray, TrajectoryBatch, clip_altitude, current_states
from sepwatch.tracking.tracker import Track

log = logging.getLogger(__name__)
TARGETS = ("ra", "rc", "rz")
INPUTS = [*FEATURES, "h"]

PARAMS: dict[str, Any] = {
    "objective": "huber",  # robust to the few bad reports that survive cleaning
    "alpha": 3.0,  # m/s: targets are residual / horizon (mean velocity correction)
    "learning_rate": 0.08,
    "num_leaves": 31,
    "min_data_in_leaf": 100,
    "feature_fraction": 0.9,
    "bagging_fraction": 0.8,
    "bagging_freq": 1,
    "lambda_l2": 1.0,
    "verbosity": -1,
    "num_threads": 0,
}


def train(
    train_df: pl.DataFrame, val_df: pl.DataFrame, out: Path, rounds: int = 800
) -> dict[str, Any]:
    out.mkdir(parents=True, exist_ok=True)
    meta: dict[str, Any] = {
        "features": INPUTS,
        "horizons": sorted(train_df["h"].unique().to_list()),
        "train_days": sorted(train_df["day"].unique().to_list()),
        "val_days": sorted(val_df["day"].unique().to_list()),
        "rows_train": train_df.height,
        "best_iteration": {},
    }
    xtr = train_df.select(INPUTS).to_numpy()
    xva = val_df.select(INPUTS).to_numpy()
    for target in TARGETS:
        params = {**PARAMS, "alpha": 1.0} if target == "rz" else PARAMS
        # residuals grow with the horizon: learn residual / h so all horizons weigh the same
        ytr = train_df[target].to_numpy() / train_df["h"].to_numpy()
        yva = val_df[target].to_numpy() / val_df["h"].to_numpy()
        dtr = lgb.Dataset(xtr, ytr, feature_name=INPUTS)
        dva = lgb.Dataset(xva, yva, reference=dtr)
        booster = lgb.train(
            params,
            dtr,
            num_boost_round=rounds,
            valid_sets=[dva],
            callbacks=[lgb.early_stopping(50, verbose=False)],
        )
        booster.save_model(str(out / f"{target}.txt"), num_iteration=booster.best_iteration)
        meta["best_iteration"][target] = booster.best_iteration
        imp = booster.feature_importance("gain")
        meta[f"importance_{target}"] = dict(
            sorted(zip(INPUTS, map(float, imp), strict=True), key=lambda kv: -kv[1])
        )
        log.info("trained", extra={"target": target, "best_iteration": booster.best_iteration})
    (out / "meta.json").write_text(json.dumps(meta, indent=2))
    return meta


def predict_residuals(boosters: dict[str, lgb.Booster], df: pl.DataFrame) -> dict[str, np.ndarray]:
    x = df.select(INPUTS).to_numpy()
    h = df["h"].to_numpy()
    return {t: np.asarray(boosters[t].predict(x)) * h for t in TARGETS}


class GBMPredictor:
    name = "gbm"

    def __init__(self, boosters: dict[str, lgb.Booster], horizons: list[float]) -> None:
        self.boosters = boosters
        self.model_h = np.array(horizons, dtype=float)

    @classmethod
    def load(cls, path: Path) -> GBMPredictor:
        meta = json.loads((path / "meta.json").read_text())
        if meta["features"] != INPUTS:
            raise ValueError("model features do not match the code")
        boosters = {t: lgb.Booster(model_file=str(path / f"{t}.txt")) for t in TARGETS}
        return cls(boosters, meta["horizons"])

    def residuals(self, tracks: list[Track], t0: float) -> FloatArray:
        """(N, Hm, 3) residuals in the aircraft frame at the model horizons."""
        f = feature_matrix(tracks, t0)
        n, hm = len(tracks), len(self.model_h)
        x = np.concatenate([np.repeat(f, hm, axis=0), np.tile(self.model_h, n)[:, None]], axis=1)
        res = np.stack([self.boosters[t].predict(x) for t in TARGETS], axis=-1) * x[:, -1:]
        return np.asarray(res, dtype=float).reshape(n, hm, 3)

    def predict(self, tracks: list[Track], t0: float, horizons: FloatArray) -> TrajectoryBatch:
        h = np.asarray(horizons, dtype=float)
        ids = [t.icao24 for t in tracks]
        if not tracks:
            return TrajectoryBatch(ids, t0, h, np.zeros((0, len(h), 3)))
        s = current_states(tracks, t0)
        res_m = self.residuals(tracks, t0)
        # interpolate residuals to the requested horizons; residual(0) = 0
        grid = np.concatenate([[0.0], self.model_h])
        res_m = np.concatenate([np.zeros((len(tracks), 1, 3)), res_m], axis=1)
        idx = np.clip(np.searchsorted(grid, h, side="right") - 1, 0, len(grid) - 2)
        w = np.clip((h - grid[idx]) / (grid[idx + 1] - grid[idx]), 0.0, 1.0)
        res = res_m[:, idx] * (1 - w)[None, :, None] + res_m[:, idx + 1] * w[None, :, None]
        u, right = frames(s[:, 3:5])
        dx = res[..., 0] * u[:, 0:1] + res[..., 1] * right[:, 0:1]
        dy = res[..., 0] * u[:, 1:2] + res[..., 1] * right[:, 1:2]
        cv = s[:, None, :3] + s[:, None, 3:] * h[None, :, None]
        pos = cv + np.stack([dx, dy, res[..., 2]], axis=-1)
        return TrajectoryBatch(ids, t0, h, clip_altitude(pos))
