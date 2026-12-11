import time

import numpy as np
import pytest

from sepwatch.alerts.manager import AlertManager
from sepwatch.conflict.detector import (
    ConflictCandidate,
    ConflictDetector,
    DetectorParams,
    candidate_pairs,
)
from sepwatch.geo.units import M_PER_NM, ft_to_m
from sepwatch.geo.zones import Zone, ZoneMap
from sepwatch.models import AlertLevel, AlertStatus
from sepwatch.prediction.base import TrajectoryBatch

NM = M_PER_NM
FT1000 = float(ft_to_m(1000))
V_EFF = float(ft_to_m(800))  # 1000 ft minus the 200 ft tolerance
TIMES = np.arange(0.0, 601.0, 10.0)


def straight(p0: tuple[float, float, float], v: tuple[float, float, float]) -> np.ndarray:
    return np.asarray(p0)[None, :] + np.asarray(v)[None, :] * TIMES[:, None]


def batch(*trajs: np.ndarray) -> TrajectoryBatch:
    ids = [chr(ord("a") + k) for k in range(len(trajs))]
    return TrajectoryBatch(ids, 0.0, TIMES, np.stack(trajs))


det = ConflictDetector()


def test_head_on_conflict() -> None:
    # 40 NM apart, closing at 2 x 230 m/s, same level
    d = 40 * NM
    a = straight((0, 0, 10_000), (230, 0, 0))
    b = straight((d, 0, 10_000), (-230, 0, 0))
    c = det.detect(batch(a, b))
    assert len(c) == 1
    expected_los = (d - 5 * NM) / 460
    assert c[0].t_los == pytest.approx(expected_los, abs=0.5)
    assert c[0].t_cpa == pytest.approx(d / 460, abs=0.5)
    assert c[0].d_h_min_nm == pytest.approx(0.0, abs=1e-6)
    assert c[0].level == AlertLevel.MTCD


def test_converging_90_degrees() -> None:
    # both reach the crossing point at t=100s -> STCA
    a = straight((-100 * 200, 0, 9000), (200, 0, 0))
    b = straight((0, -100 * 200, 9000), (0, 200, 0))
    c = det.detect(batch(a, b))
    assert len(c) == 1 and c[0].level == AlertLevel.STCA
    assert c[0].t_cpa == pytest.approx(100, abs=0.5)
    # LoS when distance = 5NM: sqrt(2) * 200 * (100 - t) = 5NM
    assert c[0].t_los == pytest.approx(100 - 5 * NM / (np.sqrt(2) * 200), abs=0.5)


def test_parallel_4nm_is_conflict_6nm_is_not() -> None:
    a = straight((0, 0, 9000), (200, 0, 0))
    assert len(det.detect(batch(a, straight((0, 4 * NM, 9000), (200, 0, 0))))) == 1
    c = det.detect(batch(a, straight((0, 4 * NM, 9000), (200, 0, 0))))[0]
    assert c.t_los == 0.0 and c.d_h_now_nm == pytest.approx(4.0)
    assert det.detect(batch(a, straight((0, 6 * NM, 9000), (200, 0, 0)))) == []


def test_same_route_2000ft_apart_no_conflict() -> None:
    a = straight((0, 0, 9000), (200, 0, 0))
    b = straight((30 * NM, 0, 9000 + 2 * FT1000), (-200, 0, 0))
    assert det.detect(batch(a, b)) == []


def test_crossing_while_climbing() -> None:
    # b climbs through a's level exactly when they cross
    a = straight((-100 * 200, 0, 9000), (200, 0, 0))
    b = straight((0, -100 * 200, 9000 - 100 * 10), (0, 200, 10))
    c = det.detect(batch(a, b))
    assert len(c) == 1
    # vertical limits LoS start: |dz| < 800 ft (effective threshold)
    assert c[0].t_los == pytest.approx(100 - V_EFF / 10, abs=0.5)


def test_climb_through_after_crossing_no_conflict() -> None:
    a = straight((-100 * 200, 0, 9000), (200, 0, 0))
    b = straight((0, -100 * 200, 9000 - 300 * 10), (0, 200, 10))  # 3000 m below at crossing
    assert det.detect(batch(a, b)) == []


def test_conflict_between_samples_is_not_missed() -> None:
    # fast head-on with an offset: minimum happens between two 10 s samples
    d = 300 * 460 + 230 * 10  # CPA at 305 s, not a multiple of 10
    a = straight((0, 0, 9000), (230, 0, 0))
    b = straight((d, 4.9 * NM, 9000), (-230, 0, 0))
    c = det.detect(batch(a, b))
    assert len(c) == 1
    assert c[0].d_h_min_nm == pytest.approx(4.9, abs=1e-3)


def test_ids_sorted_and_no_self_conflict() -> None:
    a = straight((0, 0, 9000), (200, 0, 0))
    b = straight((0, 1 * NM, 9000), (200, 0, 0))
    tb = TrajectoryBatch(["zzz", "aaa"], 0.0, TIMES, np.stack([a, b]))
    c = det.detect(tb)
    assert (c[0].a, c[0].b) == ("aaa", "zzz")
    assert det.detect(TrajectoryBatch(["x"], 0.0, TIMES, a[None])) == []


def test_tma_minima_configurable() -> None:
    a = straight((0, 0, 3000), (100, 0, 0))
    b = straight((0, 4 * NM, 3000), (100, 0, 0))
    assert ConflictDetector(DetectorParams(sep_h_nm=3.0)).detect(batch(a, b)) == []
    assert len(det.detect(batch(a, b))) == 1


def box(half_km: float, sep_nm: float, cx: float = 0.0) -> ZoneMap:
    r = half_km * 1000.0
    ring = np.array([[cx - r, -r], [cx + r, -r], [cx + r, r], [cx - r, r]])
    return ZoneMap([Zone("TMA", sep_nm, ring, [])])


def parallel_pair(gap_nm: float, x0: float = 0.0) -> TrajectoryBatch:
    a = straight((x0, 0, 3000), (100, 0, 0))
    b = straight((x0, gap_nm * NM, 3000), (100, 0, 0))
    return batch(a, b)


def test_zone_minimum_applies_where_the_closest_approach_is() -> None:
    """SW-056: a pair at 4 NM is fine in the TMA (3 NM) and a conflict en route (5 NM)."""
    zoned = ConflictDetector(DetectorParams(zones=box(50, 3.0)))
    in_tma = zoned.detect(parallel_pair(4.0))
    en_route = zoned.detect(parallel_pair(4.0, x0=200_000.0))
    assert in_tma == []
    assert len(en_route) == 1 and en_route[0].sep_h_nm == 5.0
    # inside the TMA a 2 NM pair is still a conflict, with the TMA minimum recorded
    tight = zoned.detect(parallel_pair(2.0))
    assert len(tight) == 1 and tight[0].sep_h_nm == 3.0
    # without zones, nothing changes
    assert len(det.detect(parallel_pair(4.0))) == 1


def test_zone_with_a_larger_minimum_than_the_default() -> None:
    """The spatial pre-filter must use the largest minimum, not the default one."""
    zoned = ConflictDetector(DetectorParams(zones=box(50, 8.0)))
    assert len(zoned.detect(parallel_pair(7.0))) == 1
    assert det.detect(parallel_pair(7.0)) == []


def test_zone_minimum_in_probability_mode() -> None:
    a = straight((0, 0, 9000), (200, 0, 0))
    b = straight((0, 4 * NM, 9000), (200, 0, 0))
    traj = uncertain(a, b, cross_sigma_per_s=0.2)
    inside = ConflictDetector(
        DetectorParams(probability_threshold=0.5, zones=box(50, 3.0), mc_samples=400)
    )
    assert inside.detect(traj) == []  # 4 NM apart, with little uncertainty, in a 3 NM zone
    outside = ConflictDetector(
        DetectorParams(probability_threshold=0.5, zones=box(50, 3.0, cx=500_000.0), mc_samples=400)
    )
    c = outside.detect(traj)
    assert len(c) == 1 and c[0].sep_h_nm == 5.0 and c[0].probability == pytest.approx(1.0)


def test_prefilter_matches_brute_force() -> None:
    rng = np.random.default_rng(0)
    for _ in range(200):
        n = 12
        p0 = np.column_stack(
            [
                rng.uniform(0, 150_000, n),
                rng.uniform(0, 150_000, n),
                rng.choice([9000.0, 9300.0, 10_000.0], n),
            ]
        )
        v = np.column_stack([rng.uniform(-250, 250, n), rng.uniform(-250, 250, n), np.zeros(n)])
        pos = p0[:, None, :] + v[:, None, :] * TIMES[None, :, None]
        tb = TrajectoryBatch([f"{k:02d}" for k in range(n)], 0.0, TIMES, pos)
        fast = {c.key for c in det.detect(tb)}
        # brute force on a 0.5 s grid
        fine = np.arange(0, 600.01, 0.5)
        fp = p0[:, None, :] + v[:, None, :] * fine[None, :, None]
        brute = set()
        for i in range(n):
            for j in range(i + 1, n):
                dh = np.hypot(*(fp[i, :, :2] - fp[j, :, :2]).T)
                dz = np.abs(fp[i, :, 2] - fp[j, :, 2])
                if np.any((dh < 5 * NM - 50) & (dz < V_EFF - 1)):
                    brute.add((f"{i:02d}", f"{j:02d}"))
        assert brute <= fast


def test_prefilter_reduces_pairs_and_is_fast() -> None:
    rng = np.random.default_rng(1)
    n = 500
    p0 = np.column_stack(
        [rng.uniform(0, 350_000, n), rng.uniform(0, 220_000, n), rng.uniform(1000, 12_000, n)]
    )
    v = np.column_stack([rng.uniform(-250, 250, n), rng.uniform(-250, 250, n), np.zeros(n)])
    pos = p0[:, None, :] + v[:, None, :] * TIMES[None, :, None]
    tb = TrajectoryBatch([f"{k:03d}" for k in range(n)], 0.0, TIMES, pos)
    pairs = candidate_pairs(pos, TIMES, 5 * NM)
    assert len(pairs) < n * (n - 1) / 2 / 3
    det.detect(tb)
    t0 = time.perf_counter()
    det.detect(tb)
    assert time.perf_counter() - t0 < 0.5


# ------------------------------------------------------------------ alert manager
def cand(
    a: str = "a", b: str = "b", t_los: float = 200.0, level: AlertLevel = AlertLevel.MTCD
) -> ConflictCandidate:
    return ConflictCandidate(
        a, b, level, t_los, t_los + 30, 1.0, 0.0, 10.0, 0.0, (0, 0, 0), (0, 0, 0)
    )


def test_alert_needs_confirmation() -> None:
    m = AlertManager(confirm_cycles=2, resolve_cycles=3)
    assert m.update([cand()], 0) == []
    al = m.update([cand()], 10)
    assert len(al) == 1 and al[0].status == AlertStatus.NEW
    assert m.update([cand()], 20)[0].status == AlertStatus.ONGOING


def test_single_detection_is_dropped() -> None:
    m = AlertManager()
    m.update([cand()], 0)
    m.update([], 10)
    assert m.alerts == {}


def test_flickering_conflict_keeps_one_alert() -> None:
    m = AlertManager(confirm_cycles=2, resolve_cycles=3)
    m.update([cand()], 0)
    first = m.update([cand()], 10)[0].id
    for k in range(2, 12):
        m.update([cand()] if k % 2 == 0 else [], k * 10)
    act = m.active()
    assert len(act) == 1 and act[0].id == first


def test_resolution_and_linger() -> None:
    m = AlertManager(confirm_cycles=1, resolve_cycles=2, linger_s=30)
    m.update([cand()], 0)
    m.update([], 10)
    assert m.active()[0].status == AlertStatus.NEW
    m.update([], 20)
    assert m.active()[0].status == AlertStatus.RESOLVED
    m.update([], 60)
    assert m.active() == [] and len(m.drain_closed()) == 1


def test_escalation_mtcd_to_stca_same_alert() -> None:
    m = AlertManager(confirm_cycles=1)
    a1 = m.update([cand(t_los=300)], 0)[0]
    a2 = m.update([cand(t_los=100, level=AlertLevel.STCA)], 10)[0]
    assert a1.id == a2.id and a2.level == AlertLevel.STCA and a2.max_level == AlertLevel.STCA


def test_acknowledge() -> None:
    m = AlertManager(confirm_cycles=1)
    al = m.update([cand()], 0)[0]
    assert m.acknowledge(al.id)
    assert m.update([cand()], 10)[0].status == AlertStatus.ACKNOWLEDGED
    assert not m.acknowledge(9999)


# ---------------------------------------------------------------- conflict probability (SW-055)


def uncertain(*trajs: np.ndarray, cross_sigma_per_s: float) -> TrajectoryBatch:
    """Batch with a cross-track uncertainty growing linearly with the horizon."""
    b = batch(*trajs)
    n = len(trajs)
    sigma = np.zeros((n, len(TIMES), 3))
    sigma[:, :, 1] = cross_sigma_per_s * TIMES[None, :]
    sigma[:, :, 0] = 0.5 * cross_sigma_per_s * TIMES[None, :]
    vel = b.pos[:, 1, :2] - b.pos[:, 0, :2]
    along = vel / np.linalg.norm(vel, axis=1, keepdims=True)
    return TrajectoryBatch(b.ids, 0.0, TIMES, b.pos, sigma=sigma, along=along)


PROB = ConflictDetector(DetectorParams(probability_threshold=0.5, mc_samples=400))


def test_probability_certain_conflict_and_certain_miss() -> None:
    a = straight((0, 0, 10_000), (230, 0, 0))
    b = straight((40 * NM, 0, 10_000), (-230, 0, 0))
    c = PROB.detect(uncertain(a, b, cross_sigma_per_s=0.5))
    assert len(c) == 1 and c[0].probability == pytest.approx(1.0)
    # same geometry 2000 ft apart vertically, no vertical uncertainty: never a conflict
    b_high = straight((40 * NM, 0, 10_000 + 2 * FT1000), (-230, 0, 0))
    assert PROB.detect(uncertain(a, b_high, cross_sigma_per_s=0.5)) == []


def test_probability_of_a_near_miss() -> None:
    """Parallel tracks 6 NM apart: no nominal conflict, but a large cross-track uncertainty
    gives a probability between 0 and 1, which grows with the uncertainty."""
    a = straight((0, 0, 9000), (200, 0, 0))
    b = straight((0, 6 * NM, 9000), (200, 0, 0))
    nominal = ConflictDetector()
    small = uncertain(a, b, cross_sigma_per_s=0.2)
    large = uncertain(a, b, cross_sigma_per_s=3.0)
    assert nominal.detect(small) == []
    i, j = np.array([0]), np.array([1])
    p_small = PROB.probability(small, i, j)[0][0]
    p_large, t_med = PROB.probability(large, i, j)
    assert p_small < 0.05
    assert 0.2 < p_large[0] < 0.95
    assert 0 < t_med[0] <= 600
    low = ConflictDetector(DetectorParams(probability_threshold=0.1))
    c = low.detect(large)
    assert len(c) == 1 and c[0].probability == pytest.approx(p_large[0], abs=0.1)
    # the threshold filters it out
    assert ConflictDetector(DetectorParams(probability_threshold=0.99)).detect(large) == []


def test_probability_is_deterministic_and_shown_without_threshold() -> None:
    a = straight((0, 0, 9000), (200, 0, 0))
    b = straight((0, 4 * NM, 9000), (200, 0, 0))
    traj = uncertain(a, b, cross_sigma_per_s=2.0)
    p1 = ConflictDetector().detect(traj)
    p2 = ConflictDetector().detect(traj)
    assert len(p1) == 1 and p1[0].probability is not None
    assert p1[0].probability == p2[0].probability
    # without uncertainty there is no probability
    assert ConflictDetector().detect(batch(a, b))[0].probability is None


def test_probabilistic_screen_matches_brute_force() -> None:
    """The pre-filter of the probabilistic mode never drops a pair that reaches the threshold
    (brute force: Monte-Carlo on every pair within a very wide radius)."""
    rng = np.random.default_rng(3)
    for _ in range(15):
        n = 40
        p0 = np.column_stack(
            [rng.uniform(0, 150_000, n), rng.uniform(0, 150_000, n), rng.uniform(8000, 9500, n)]
        )
        hdg = rng.uniform(0, 2 * np.pi, n)
        v = np.column_stack(
            [200 * np.sin(hdg), 200 * np.cos(hdg), rng.choice([0.0, 0.0, 5.0, -5.0], n)]
        )
        pos = p0[:, None, :] + v[:, None, :] * TIMES[None, :, None]
        sigma = np.zeros((n, len(TIMES), 3))
        growth = rng.uniform(0.5, 8.0, n)[:, None]
        sigma[..., 0] = growth * TIMES[None, :]
        sigma[..., 1] = 0.5 * growth * TIMES[None, :]
        sigma[..., 2] = 0.1 * growth * TIMES[None, :]
        along = v[:, :2] / 200.0
        traj = TrajectoryBatch(
            [f"{k:03d}" for k in range(n)], 0.0, TIMES, pos, sigma=sigma, along=along
        )
        for th in (0.1, 0.5):
            d = ConflictDetector(DetectorParams(probability_threshold=th))
            wide = candidate_pairs(pos, TIMES, 200_000.0)
            p_all, _ = d.probability(traj, wide[:, 0], wide[:, 1])
            hits = wide[p_all >= th]
            expected = {(f"{i:03d}", f"{j:03d}") for i, j in hits}
            assert {c.key for c in d.detect(traj)} == expected
