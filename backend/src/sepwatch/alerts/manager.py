"""Alert lifecycle with hysteresis (SW-053).

PENDING   detected, not yet confirmed (fewer than `confirm_cycles` consecutive detections)
NEW       confirmed this cycle
ONGOING   confirmed for more than one cycle
ACKNOWLEDGED  an operator acknowledged it (stays until resolved)
RESOLVED  not detected for `resolve_cycles` consecutive cycles; kept for `linger_s` seconds
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field

from sepwatch.conflict.detector import ConflictCandidate
from sepwatch.models import AlertLevel, AlertStatus

_ids = itertools.count(1)


@dataclass
class Alert:
    id: int
    a: str
    b: str
    status: AlertStatus
    level: AlertLevel
    first_seen: float
    last_seen: float
    candidate: ConflictCandidate
    hits: int = 1
    misses: int = 0
    max_level: AlertLevel = AlertLevel.MTCD
    resolved_at: float | None = None
    initial_t_los: float = 0.0
    # filled by the outcome tracker (SW-054)
    observed_min_h_nm: float | None = None
    observed_v_at_min_ft: float | None = None
    outcome: str | None = None
    predictor: str | None = None  # the one that raised it
    history: list[tuple[float, float, float]] = field(default_factory=list)  # (t, t_los, d_min)

    @property
    def key(self) -> tuple[str, str]:
        return (self.a, self.b)

    @property
    def visible(self) -> bool:
        return self.status != AlertStatus.PENDING


class AlertManager:
    def __init__(
        self, confirm_cycles: int = 2, resolve_cycles: int = 3, linger_s: float = 30.0
    ) -> None:
        self.confirm_cycles = confirm_cycles
        self.resolve_cycles = resolve_cycles
        self.linger_s = linger_s
        self.alerts: dict[tuple[str, str], Alert] = {}
        self.closed: list[Alert] = []  # resolved alerts, for persistence and stats

    def update(self, candidates: list[ConflictCandidate], t: float) -> list[Alert]:
        seen: set[tuple[str, str]] = set()
        for c in candidates:
            seen.add(c.key)
            al = self.alerts.get(c.key)
            if al is None or al.status == AlertStatus.RESOLVED:
                if al is not None:
                    self.closed.append(al)
                al = Alert(
                    id=next(_ids),
                    a=c.a,
                    b=c.b,
                    status=AlertStatus.PENDING,
                    level=c.level,
                    first_seen=t,
                    last_seen=t,
                    candidate=c,
                    max_level=c.level,
                    initial_t_los=c.t_los,
                )
                self.alerts[c.key] = al
            else:
                al.hits += 1
                al.misses = 0
                al.last_seen = t
                al.candidate = c
                al.level = c.level
                if c.level == AlertLevel.STCA:
                    al.max_level = AlertLevel.STCA
            al.history.append((t, c.t_los, c.d_h_min_nm))
            if al.status == AlertStatus.PENDING and al.hits >= self.confirm_cycles:
                al.status = AlertStatus.NEW
            elif al.status == AlertStatus.NEW:
                al.status = AlertStatus.ONGOING

        for key, al in list(self.alerts.items()):
            if key in seen:
                continue
            if al.status == AlertStatus.RESOLVED:
                assert al.resolved_at is not None
                if t - al.resolved_at > self.linger_s:
                    self.closed.append(al)
                    del self.alerts[key]
                continue
            al.misses += 1
            if al.status == AlertStatus.PENDING:
                del self.alerts[key]  # never confirmed: drop silently
            elif al.misses >= self.resolve_cycles:
                al.status = AlertStatus.RESOLVED
                al.resolved_at = t
        return self.active()

    def acknowledge(self, alert_id: int) -> bool:
        for al in self.alerts.values():
            if al.id == alert_id and al.status in (AlertStatus.NEW, AlertStatus.ONGOING):
                al.status = AlertStatus.ACKNOWLEDGED
                return True
        return False

    def active(self) -> list[Alert]:
        return sorted(
            (a for a in self.alerts.values() if a.visible),
            key=lambda a: (a.status == AlertStatus.RESOLVED, a.candidate.t_los),
        )

    def drain_closed(self) -> list[Alert]:
        out, self.closed = self.closed, []
        return out
