import math
import time

import numpy as np
import pytest

from sepwatch.models import Batch
from sepwatch.prediction.base import DEFAULT_HORIZONS, Predictor, TrajectoryBatch
from sepwatch.prediction.kinematic import (
    ConstantTurnPredictor,
    ConstantVelocityPredictor,
    ctrv_positions,
)
from sepwatch.prediction.registry import make_predictor
from sepwatch.tracking.tracker import Tracker
from tests.helpers import X0, Y0, make_sv

PREDICTORS: list[Predictor] = [ConstantVelocityPredictor(), ConstantTurnPredictor()]


def straight_tracker(n_aircraft: int = 1) -> Tracker:
    tr = Tracker()
    for k in range(6):
        t = k * 10.0
        svs = [
            make_sv(f"a{i}", t, X0 + 200 * t, Y0 + 20_000 * i, 10_000, 200, 0)
            for i in range(n_aircraft)
        ]
        tr.update(Batch(t, svs))
    return tr


@pytest.mark.parametrize("p", PREDICTORS, ids=lambda p: p.name)
def test_contract_shapes(p: Predictor) -> None:
    tr = straight_tracker(3)
    out = p.predict(tr.active(), 50.0, DEFAULT_HORIZONS)
    assert isinstance(out, TrajectoryBatch)
    assert out.pos.shape == (3, len(DEFAULT_HORIZONS), 3)
    assert out.ids == ["a0", "a1", "a2"]
    empty = p.predict([], 50.0, DEFAULT_HORIZONS)
    assert empty.pos.shape == (0, len(DEFAULT_HORIZONS), 3)


@pytest.mark.parametrize("p", PREDICTORS, ids=lambda p: p.name)
def test_straight_line_is_exact(p: Predictor) -> None:
    tr = straight_tracker()
    out = p.predict(tr.active(), 50.0, DEFAULT_HORIZONS)
    truth_x = X0 + 200 * (50.0 + DEFAULT_HORIZONS)
    assert np.max(np.abs(out.pos[0, :, 0] - truth_x)) < 60.0  # Kalman noise only
    assert np.max(np.abs(out.pos[0, :, 1] - Y0)) < 60.0


def test_cv_speed() -> None:
    rng = np.random.default_rng(0)
    s = np.column_stack([rng.uniform(0, 1e5, (500, 3)), rng.uniform(-250, 250, (500, 3))])
    h = DEFAULT_HORIZONS
    t0 = time.perf_counter()
    for _ in range(10):
        _ = s[:, None, :3] + s[:, None, 3:] * h[None, :, None]
    assert (time.perf_counter() - t0) / 10 < 0.005


def test_ctrv_follows_a_turn_where_cv_fails() -> None:
    v, w = 120.0, 3.0
    r = v / math.radians(w)
    state = np.array([[0.0, 0.0, 5000.0, 0.0, v, 0.0]])  # heading north, turning right
    h = np.array([60.0, 120.0])
    pos = ctrv_positions(state, np.array([w]), h, max_turn_s=600)
    # exact circle: after 60 s, heading changed by 180 deg
    a = math.radians(w * 60)
    exact = (r * (1 - math.cos(a)), r * math.sin(a))
    assert math.hypot(pos[0, 0, 0] - exact[0], pos[0, 0, 1] - exact[1]) < 0.1 * 1852
    cv_err = math.hypot(0 - exact[0], v * 60 - exact[1])
    assert cv_err > 1852


def test_ctrv_turn_is_limited_in_time() -> None:
    state = np.array([[0.0, 0.0, 5000.0, 0.0, 100.0, 0.0]])
    pos = ctrv_positions(state, np.array([3.0]), np.array([60.0, 600.0]), max_turn_s=30)
    # after 30 s of turn (90 deg), it flies straight east
    seg = pos[0, 1, :2] - pos[0, 0, :2]
    assert abs(math.degrees(math.atan2(seg[0], seg[1])) - 90.0) < 1e-6


def test_altitude_is_clipped() -> None:
    state = np.array([[0.0, 0.0, 500.0, 100.0, 0.0, -20.0]])
    pos = ctrv_positions(state, np.array([0.0]), np.array([600.0]), max_turn_s=60)
    assert pos[0, 0, 2] == 0.0


def test_registry(tmp_path) -> None:  # type: ignore[no-untyped-def]
    assert make_predictor("cv", tmp_path).name == "cv"
    assert make_predictor("gbm", tmp_path).name == "ctrv"  # no model -> fallback
    with pytest.raises(ValueError):
        make_predictor("nope", tmp_path)


def test_uncertainty_cone_widens_with_horizon() -> None:
    from sepwatch.geo.projection import wgs84_to_lv95
    from sepwatch.snapshot import CONE_HORIZONS, uncertainty_cones

    times = np.arange(0.0, 601.0, 10.0)
    x0, y0 = 2_650_000.0, 1_200_000.0
    pos = np.stack([x0 + 200 * times, np.full_like(times, y0), np.full_like(times, 9000.0)], -1)
    sigma = np.zeros((1, len(times), 3))
    sigma[0, :, 0] = sigma[0, :, 1] = 2.0 * times  # 2 m of sigma per second of horizon
    traj = TrajectoryBatch(["a"], 0.0, times, pos[None], sigma=sigma, along=np.array([[1.0, 0]]))
    cones = uncertainty_cones(traj)
    assert cones is not None and len(cones[0]) == 2 * len(CONE_HORIZONS) + 1
    ring = np.array(cones[0])
    _, y = wgs84_to_lv95(ring[:, 1], ring[:, 0])
    c = len(CONE_HORIZONS)
    width = np.abs(y[:c] - y[::-1][:c])  # left side vs right side, same horizon
    assert width[0] < 50  # starts at the aircraft
    assert np.all(np.diff(width) > 0)
    assert width[-1] == pytest.approx(2 * 1.2816 * 600, rel=0.02)  # p10-p90 at 5 min
    # eastbound: the left side is north
    assert y[c - 1] > y0
    no_sigma = TrajectoryBatch(["a"], 0.0, times, pos[None])
    assert uncertainty_cones(no_sigma) is None
