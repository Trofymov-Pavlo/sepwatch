"""Traffic and alert statistics over the day, for the statistics page (SW-07A).

Series are keyed by simulated time, so a replay that loops or seeks back overwrites the same
buckets instead of counting them twice.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sepwatch.alerts.manager import Alert

TRACK_BUCKET_S = 60
ALERT_BUCKET_S = 600
KEPT_S = 86_400  # bounded memory in live mode
OUTCOMES = ("true_conflict", "near", "false_alert")


class StatsHistory:
    def __init__(self) -> None:
        self._tracks: dict[int, int] = {}  # bucket start -> aircraft tracked
        self._alerts: dict[int, set[tuple[str, str]]] = {}  # bucket start -> pairs in alert
        self._outcomes: dict[str, dict[str, int]] = {}  # predictor -> outcome -> alerts

    def record(self, t: float, n_tracks: int, alerts: Iterable[Alert]) -> None:
        """Call once per cycle with the confirmed alerts."""
        self._tracks[int(t // TRACK_BUCKET_S) * TRACK_BUCKET_S] = n_tracks
        self._alerts.setdefault(int(t // ALERT_BUCKET_S) * ALERT_BUCKET_S, set())
        for al in alerts:
            start = int(al.first_seen // ALERT_BUCKET_S) * ALERT_BUCKET_S
            self._alerts.setdefault(start, set()).add(al.key)
        for series in (self._tracks, self._alerts):
            for old in [k for k in series if k < t - KEPT_S]:
                del series[old]

    def close(self, predictor: str, outcome: str) -> None:
        """Count one finished alert for the predictor that raised it."""
        counts = self._outcomes.setdefault(predictor, dict.fromkeys(OUTCOMES, 0))
        counts[outcome] += 1

    def payload(self) -> dict[str, Any]:
        return {
            "track_bucket_s": TRACK_BUCKET_S,
            "alert_bucket_s": ALERT_BUCKET_S,
            "tracks": sorted(self._tracks.items()),
            "alerts": sorted((t, len(pairs)) for t, pairs in self._alerts.items()),
            "outcomes": self._outcomes,
        }
