"""Predictor selection by name (SW-043)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import cast

from sepwatch.prediction.base import Predictor
from sepwatch.prediction.kinematic import ConstantTurnPredictor, ConstantVelocityPredictor

log = logging.getLogger(__name__)

KINEMATIC: dict[str, Callable[[], Predictor]] = {
    "cv": ConstantVelocityPredictor,
    "ctrv": ConstantTurnPredictor,
}


def available(model_dir: Path) -> list[str]:
    names = list(KINEMATIC)
    if (model_dir / "gbm").is_dir():
        names.append("gbm")
    return names


def make_predictor(name: str, model_dir: Path) -> Predictor:
    if name in KINEMATIC:
        return KINEMATIC[name]()
    if name == "gbm":
        try:
            from sepwatch.ml.gbm import GBMPredictor

            return cast(Predictor, GBMPredictor.load(model_dir / "gbm"))
        except Exception as e:  # missing or corrupted model -> safe fallback
            log.warning("cannot load gbm model (%s), falling back to ctrv", e)
            return ConstantTurnPredictor()
    raise ValueError(f"unknown predictor {name!r}")
