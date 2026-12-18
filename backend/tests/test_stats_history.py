from sepwatch.alerts.manager import Alert
from sepwatch.models import AlertLevel, AlertStatus
from sepwatch.stats_history import KEPT_S, StatsHistory


def _alert(a: str, b: str, first_seen: float) -> Alert:
    return Alert(
        id=1,
        a=a,
        b=b,
        status=AlertStatus.NEW,
        level=AlertLevel.MTCD,
        first_seen=first_seen,
        last_seen=first_seen,
        candidate=None,  # type: ignore[arg-type]
    )


def test_replaying_the_same_period_does_not_count_twice() -> None:
    h = StatsHistory()
    for _ in range(2):  # a replay loop
        h.record(600.0, 3, [_alert("a", "b", 600.0)])
        h.record(610.0, 4, [_alert("a", "b", 600.0), _alert("c", "d", 610.0)])
    p = h.payload()
    assert p["tracks"] == [(600, 4)]
    assert p["alerts"] == [(600, 2)]


def test_quiet_buckets_are_kept_and_old_ones_dropped() -> None:
    h = StatsHistory()
    h.record(0.0, 1, [])
    h.record(700.0, 1, [])
    assert h.payload()["alerts"] == [(0, 0), (600, 0)]
    h.record(KEPT_S + 700.0, 1, [])
    assert [t for t, _ in h.payload()["alerts"]] == [KEPT_S + 600]


def test_outcomes_are_counted_per_predictor() -> None:
    h = StatsHistory()
    h.close("cv", "false_alert")
    h.close("cv", "true_conflict")
    h.close("gbm", "near")
    assert h.payload()["outcomes"] == {
        "cv": {"true_conflict": 1, "near": 0, "false_alert": 1},
        "gbm": {"true_conflict": 0, "near": 1, "false_alert": 0},
    }
