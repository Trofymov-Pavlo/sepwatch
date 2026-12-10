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
