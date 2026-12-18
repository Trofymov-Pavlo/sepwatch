import math

import numpy as np

from sepwatch.models import Batch, FlightPhase, TrackStatus
from sepwatch.tracking.kalman import KalmanCV
from sepwatch.tracking.tracker import Tracker, classify_phase
from tests.helpers import X0, Y0, make_sv


def test_kalman_reduces_noise_on_straight_line() -> None:
    rng = np.random.default_rng(0)
    v = np.array([200.0, 50.0, 5.0])
    kf = KalmanCV(np.array([0, 0, 10_000, 0, 0, 0], dtype=float))
    raw_err, filt_err = [], []
    for k in range(1, 60):
        t = 10.0 * k
        truth = np.array([0, 0, 10_000]) + v * t
        z = truth + rng.normal(0, [30, 30, 15])
        kf.predict(10.0)
        kf.update(z)
        if k > 10:
            raw_err.append(np.linalg.norm(z - truth))
            filt_err.append(np.linalg.norm(kf.x[:3] - truth))
    assert np.mean(filt_err) < np.mean(raw_err)
    assert np.allclose(kf.x[3:], v, atol=3.0)


def test_kalman_velocity_converges_fast_with_full_measurement() -> None:
    v = np.array([150.0, -100.0, 0.0])
    kf = KalmanCV(np.array([0, 0, 9000, 0, 0, 0], dtype=float))
    for k in range(1, 4):
        kf.predict(7.0 if k % 2 else 13.0)  # irregular time steps
        t = sum(7.0 if i % 2 else 13.0 for i in range(1, k + 1))
        kf.update(np.array([v[0] * t, v[1] * t, 9000, *v]))
    assert np.allclose(kf.x[3:], v, atol=3.0)


def _straight(tr: Tracker, icao: str, n: int, dt: float = 10.0, t0: float = 0.0) -> None:
    for k in range(n):
        t = t0 + k * dt
        tr.update(Batch(t, [make_sv(icao, t, X0 + 200 * t, Y0, 10_000, 200, 0)]))


def test_track_lifecycle() -> None:
    tr = Tracker()
    _straight(tr, "a", 1)
    assert tr.tracks["a"].status == TrackStatus.TENTATIVE and tr.active() == []
    _straight(tr, "a", 3)
    assert tr.tracks["a"].status == TrackStatus.CONFIRMED
    assert len(tr.active()) == 1
    tr.update(Batch(60.0, []))
    assert tr.tracks["a"].status == TrackStatus.COASTING
    tr.update(Batch(200.0, []))
    assert "a" not in tr.tracks


def test_duplicate_reports_ignored() -> None:
    tr = Tracker()
    sv = make_sv("a", 10.0, X0, Y0, 10_000, 200, 0)
    tr.update(Batch(10.0, [sv]))
    tr.update(Batch(10.0, [sv]))
    assert tr.tracks["a"].n_updates == 1


def test_tracker_velocity_matches_truth() -> None:
    tr = Tracker()
    _straight(tr, "a", 6)
    t = tr.tracks["a"]
    assert abs(t.ground_speed_ms - 200.0) < 2.0
    assert abs(((t.heading_deg - 90.0) + 180) % 360 - 180) < 1.0


def test_history_is_bounded() -> None:
    tr = Tracker()
    _straight(tr, "a", 200)  # 2000 s
    hist = tr.tracks["a"].history
    assert hist[-1][0] - hist[0][0] <= 600.0


def test_turn_rate_estimation() -> None:
    tr = Tracker()
    omega = math.radians(3.0)  # standard rate turn, 3 deg/s, clockwise
    v, r = 120.0, 120.0 / math.radians(3.0)
    for k in range(10):
        t = k * 5.0
        a = omega * t
        x, y = X0 + r * (1 - math.cos(a)), Y0 + r * math.sin(a)
        tr.update(Batch(t, [make_sv("a", t, x, y, 5000, v * math.sin(a), v * math.cos(a))]))
    assert abs(tr.tracks["a"].turn_rate_deg_s() - 3.0) < 0.3


def test_phase_classification() -> None:
    assert classify_phase(10.0, 3000) == FlightPhase.CLIMB
    assert classify_phase(-10.0, 3000) == FlightPhase.DESCENT
    assert classify_phase(0.0, 11_000) == FlightPhase.CRUISE
    assert classify_phase(0.0, 3000) == FlightPhase.LEVEL_LOW


def test_phase_smoothing_needs_three_consistent_cycles() -> None:
    tr = Tracker()
    t, z = 0.0, 3000.0
    for k in range(4):  # level at low altitude
        t = k * 10.0
        tr.update(Batch(t, [make_sv("a", t, X0, Y0 + 100 * t, z, 0, 100, 0)]))
    assert tr.tracks["a"].phase == FlightPhase.LEVEL_LOW
    t += 10
    tr.update(Batch(t, [make_sv("a", t, X0, Y0 + 100 * t, z + 100, 0, 100, 10)]))
    assert tr.tracks["a"].phase == FlightPhase.LEVEL_LOW  # one cycle is not enough
    for _ in range(3):
        t += 10
        z += 100
        tr.update(Batch(t, [make_sv("a", t, X0, Y0 + 100 * t, z, 0, 100, 10)]))
    assert tr.tracks["a"].phase == FlightPhase.CLIMB


def test_turn_rate_matches_unwrapped_regression_on_irregular_samples() -> None:
    tracker = Tracker()
    _straight(tracker, "a", 3)
    track = tracker.tracks["a"]
    track.t = 1_800_000_000.0
    times = np.array([-40.0, -26.5, -12.0, -5.0, 0.0])
    for headings in ([340, 359, 4, 17, 15], [20, 2, 359, 345, 341], [0, 100, 210, 300, 359]):
        track.history.clear()
        track.history.append((track.t - 41, 0, 0, 0, 1, 0, 0))
        for dt, hdg in zip(times, np.radians(headings), strict=True):
            track.history.append((track.t + dt, 0, 0, 0, math.sin(hdg), math.cos(hdg), 0))
        slope = np.polyfit(times, np.unwrap(headings, period=360), 1)[0]
        assert abs(track.turn_rate_deg_s() - np.clip(slope, -6, 6)) < 1e-10
    track.history.clear()
    assert track.turn_rate_deg_s() == 0.0
