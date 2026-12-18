"""LightGBM trajectory model (SW-092), its online predictor (SW-093) and its quantile
variants (SW-095).

Three regressors (along-track, cross-track, vertical residual) take the track features plus the
horizon as input. Predicting the residual with respect to the constant-velocity extrapolation
keeps the problem small and makes the baseline the natural fallback (residual = 0).

Quantile models give a p10-p90 band for each residual. Raw quantile regression is often
over-confident, so the band is widened by a split-conformal correction computed on the
validation day: the smallest margin that puts 80 % of validation residuals inside the band,
per target and per horizon. Compact vertical bands use a relative correction because many
level-flight residuals are exactly zero.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import lightgbm as lgb
import numpy as np
import polars as pl

from sepwatch.ml.features import (
    FEATURES,
    feature_matrix,
    interpolate_horizons,
    positions_from_residuals,
)
from sepwatch.prediction.base import FloatArray, TrajectoryBatch, clip_altitude, current_states
from sepwatch.tracking.tracker import Track

log = logging.getLogger(__name__)
TARGETS = ("ra", "rc", "rz")
INPUTS = [*FEATURES, "h"]
Q_LO, Q_HI = 0.1, 0.9
Z_80 = 1.2816  # standard normal p90: a p10-p90 band is 2 * 1.2816 sigma wide
# The uncertainty grows smoothly: it is computed at fewer horizons than the position and
# interpolated in between, which halves the cost of the six quantile models.
SIGMA_HORIZONS = (30.0, 60.0, 120.0, 300.0, 600.0)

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
    train_df: pl.DataFrame,
    val_df: pl.DataFrame,
    out: Path,
    rounds: int = 800,
    *,
    compact: bool = False,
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
    if compact:
        meta["profile"] = "compact"
    xtr = train_df.select(INPUTS).to_numpy()
    xva = val_df.select(INPUTS).to_numpy()
    for target in TARGETS:
        params = {**PARAMS, "alpha": 1.0} if target == "rz" else PARAMS
        if compact:
            params = {**params, "learning_rate": 0.18, "num_threads": 6, "force_col_wise": True}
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


def _qname(target: str, q: float) -> str:
    return f"{target}_q{round(q * 100):02d}"


def train_quantiles(
    train_df: pl.DataFrame,
    val_df: pl.DataFrame,
    out: Path,
    rounds: int = 400,
    *,
    compact: bool = False,
) -> dict[str, Any]:
    """p10 / p90 models for each residual, then split-conformal widening on val_df (SW-095)."""
    out.mkdir(parents=True, exist_ok=True)
    xtr = train_df.select(INPUTS).to_numpy()
    xva = val_df.select(INPUTS).to_numpy()
    h_tr, h_va = train_df["h"].to_numpy(), val_df["h"].to_numpy()
    horizons = sorted(val_df["h"].unique().to_list())
    meta: dict[str, Any] = {"quantiles": [Q_LO, Q_HI], "horizons": horizons, "conformal": {}}
    if compact:
        meta["profile"] = "compact"
    for target in TARGETS:
        ytr, yva = train_df[target].to_numpy() / h_tr, val_df[target].to_numpy() / h_va
        band = []
        for q in (Q_LO, Q_HI):
            params = {**PARAMS, "objective": "quantile", "alpha": q}
            if compact:
                params.update(learning_rate=0.15, num_threads=4, force_col_wise=True)
            dtr = lgb.Dataset(xtr, ytr, feature_name=INPUTS)
            dva = lgb.Dataset(xva, yva, reference=dtr)
            booster = lgb.train(
                params,
                dtr,
                num_boost_round=rounds,
                valid_sets=[dva],
                callbacks=[lgb.early_stopping(30, verbose=False)],
            )
            booster.save_model(str(out / f"{_qname(target, q)}.txt"))
            band.append(np.asarray(booster.predict(xva, num_iteration=booster.best_iteration)))
        lo, hi = band[0] * h_va, band[1] * h_va
        y = val_df[target].to_numpy()
        if compact and target == "rz":
            # Use a relative score with a one-metre half-width floor. A fixed additive
            # correction produces many tied scores on level flights.
            score = np.abs(y - (lo + hi) / 2) / np.maximum((hi - lo) / 2, 1.0)
            meta["vertical_scale"] = [
                float(np.quantile(score[h_va == h], Q_HI - Q_LO)) for h in horizons
            ]
            meta["conformal"][target] = [0.0] * len(horizons)
        else:
            score = np.maximum(lo - y, y - hi)
            meta["conformal"][target] = [
                float(np.quantile(score[h_va == h], Q_HI - Q_LO)) for h in horizons
            ]
        log.info("quantiles trained", extra={"target": target})
    (out / "quantiles.json").write_text(json.dumps(meta, indent=2))
    return meta


def train_compact(train_df: pl.DataFrame, val_df: pl.DataFrame, out: Path) -> None:
    """Train a self-contained low-latency profile, including all six quantile models."""
    if train_df.is_empty() or val_df.is_empty():
        raise ValueError("training and validation data are required")
    if set(train_df["day"].unique()) & set(val_df["day"].unique()):
        raise ValueError("training and validation days overlap")
    if set(train_df["h"].unique()) != set(val_df["h"].unique()):
        raise ValueError("training and validation horizons differ")
    train(train_df, val_df, out, rounds=300, compact=True)
    train_quantiles(train_df, val_df, out, rounds=70, compact=True)


def predict_residuals(boosters: dict[str, lgb.Booster], df: pl.DataFrame) -> dict[str, np.ndarray]:
    x = df.select(INPUTS).to_numpy()
    h = df["h"].to_numpy()
    return {t: np.asarray(boosters[t].predict(x)) * h for t in TARGETS}


@dataclass
class QuantileModel:
    """p10 / p90 boosters per target and the conformal margin per (target, model horizon)."""

    lo: dict[str, lgb.Booster]
    hi: dict[str, lgb.Booster]
    horizons: FloatArray
    margin: dict[str, FloatArray]
    vertical_scale: FloatArray | None = None

    @classmethod
    def load(cls, path: Path) -> QuantileModel | None:
        f = path / "quantiles.json"
        if not f.exists():
            return None
        meta = json.loads(f.read_text())

        def booster(t: str, q: float) -> lgb.Booster:
            return lgb.Booster(model_file=str(path / f"{_qname(t, q)}.txt"))

        return cls(
            lo={t: booster(t, Q_LO) for t in TARGETS},
            hi={t: booster(t, Q_HI) for t in TARGETS},
            horizons=np.array(meta["horizons"], dtype=float),
            vertical_scale=np.asarray(meta["vertical_scale"], dtype=float)
            if "vertical_scale" in meta
            else None,
            margin={t: np.array(meta["conformal"][t], dtype=float) for t in TARGETS},
        )

    def band(self, x: FloatArray) -> tuple[FloatArray, FloatArray]:
        """Calibrated (lo, hi) residuals (M, 3) in meters for input rows x (M, INPUTS)."""
        h = x[:, -1]
        k = np.clip(np.searchsorted(self.horizons, h), 0, len(self.horizons) - 1)
        lo = np.stack([self.lo[t].predict(x) * h - self.margin[t][k] for t in TARGETS], axis=-1)
        hi = np.stack([self.hi[t].predict(x) * h + self.margin[t][k] for t in TARGETS], axis=-1)
        if self.vertical_scale is not None:
            center = (hi[:, 2] + lo[:, 2]) / 2
            raw_half = (hi[:, 2] - lo[:, 2]) / 2
            half = np.maximum(raw_half, 1.0) * self.vertical_scale[k]
            lo[:, 2], hi[:, 2] = center - half, center + half
        return np.asarray(lo, dtype=float), np.asarray(hi, dtype=float)


def coverage(q: QuantileModel, df: pl.DataFrame) -> pl.DataFrame:
    """Share of real residuals inside the calibrated p10-p90 band, per horizon and axis."""
    lo, hi = q.band(df.select(INPUTS).to_numpy())
    y = df.select(TARGETS).to_numpy()
    inside = (y >= lo) & (y <= hi)
    return (
        pl.DataFrame({"h": df["h"], **{f"cov_{t}": inside[:, k] for k, t in enumerate(TARGETS)}})
        .group_by("h")
        .agg(pl.len().alias("n"), *[pl.col(f"cov_{t}").mean() for t in TARGETS])
        .sort("h")
    )


class GBMPredictor:
    name = "gbm"

    def __init__(
        self,
        boosters: dict[str, lgb.Booster],
        horizons: list[float],
        quantiles: QuantileModel | None = None,
    ) -> None:
        self.boosters = boosters
        self.model_h = np.array(horizons, dtype=float)
        self.quantiles = quantiles

    @classmethod
    def load(cls, path: Path) -> GBMPredictor:
        meta = json.loads((path / "meta.json").read_text())
        if meta["features"] != INPUTS:
            raise ValueError("model features do not match the code")
        boosters = {t: lgb.Booster(model_file=str(path / f"{t}.txt")) for t in TARGETS}
        return cls(boosters, meta["horizons"], QuantileModel.load(path))

    @staticmethod
    def _inputs(f: FloatArray, horizons: FloatArray) -> FloatArray:
        n, hm = len(f), len(horizons)
        return np.concatenate([np.repeat(f, hm, axis=0), np.tile(horizons, n)[:, None]], axis=1)

    def residuals(self, tracks: list[Track], t0: float) -> FloatArray:
        """(N, Hm, 3) residuals in the aircraft frame at the model horizons."""
        x = self._inputs(feature_matrix(tracks, t0), self.model_h)
        res = np.stack([self.boosters[t].predict(x) for t in TARGETS], axis=-1) * x[:, -1:]
        return np.asarray(res, dtype=float).reshape(len(tracks), len(self.model_h), 3)

    def predict(self, tracks: list[Track], t0: float, horizons: FloatArray) -> TrajectoryBatch:
        h = np.asarray(horizons, dtype=float)
        ids = [t.icao24 for t in tracks]
        if not tracks:
            return TrajectoryBatch(ids, t0, h, np.zeros((0, len(h), 3)))
        s = current_states(tracks, t0)
        f = feature_matrix(tracks, t0)
        x = self._inputs(f, self.model_h)
        res_m = np.stack([self.boosters[t].predict(x) for t in TARGETS], axis=-1) * x[:, -1:]
        res_m = np.asarray(res_m, dtype=float).reshape(len(tracks), len(self.model_h), 3)
        pos, u = positions_from_residuals(s, res_m, self.model_h, h)
        sigma = None
        if self.quantiles is not None:
            hs = np.array([v for v in SIGMA_HORIZONS if v in self.quantiles.horizons])
            lo, hi = self.quantiles.band(self._inputs(f, hs))
            width = np.maximum(hi - lo, 0.0).reshape(len(tracks), len(hs), 3)
            sigma = interpolate_horizons(width / (2 * Z_80), hs, h)
        return TrajectoryBatch(ids, t0, h, clip_altitude(pos), sigma=sigma, along=u)
