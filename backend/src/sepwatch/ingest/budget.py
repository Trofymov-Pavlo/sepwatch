"""Daily OpenSky credit budget and adaptive polling interval (SW-012).

The free tier gives a fixed number of credits per UTC day. One /states/all call over an area
below 25 deg^2 costs one credit. We split the remaining credits between the remaining peak and
off-peak time of the day, giving peak hours a higher share (weight), and never poll faster than
`min_interval_s`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

LOCAL_TZ = ZoneInfo("Europe/Zurich")


def credit_cost(area_deg2: float) -> int:
    """Credit cost of one /states/all call, by bounding box area (OpenSky documentation)."""
    if area_deg2 <= 25:
        return 1
    if area_deg2 <= 100:
        return 2
    if area_deg2 <= 400:
        return 3
    return 4


@dataclass
class CreditBudget:
    daily_credits: int = 4000
    cost_per_call: int = 1
    min_interval_s: float = 10.0
    peak_hours_local: tuple[int, int] = (6, 20)
    peak_weight: float = 3.0  # a peak second is worth 3 off-peak seconds
    _day: str = ""
    _used: int = 0
    server_remaining: int | None = None  # from X-Rate-Limit-Remaining when available

    def _roll(self, now: datetime) -> None:
        day = now.astimezone(UTC).strftime("%Y-%m-%d")
        if day != self._day:
            self._day = day
            self._used = 0
            self.server_remaining = None

    def record_call(self, now: datetime) -> None:
        self._roll(now)
        self._used += self.cost_per_call

    def remaining(self, now: datetime) -> int:
        self._roll(now)
        local = self.daily_credits - self._used
        if self.server_remaining is not None:
            local = min(local, self.server_remaining)
        return max(local, 0)

    def _is_peak(self, t: datetime) -> bool:
        h = t.astimezone(LOCAL_TZ).hour
        return self.peak_hours_local[0] <= h < self.peak_hours_local[1]

    def _weighted_seconds_left(self, now: datetime) -> tuple[float, bool]:
        """Weighted seconds until the end of the UTC day, and whether `now` is peak."""
        end = (now.astimezone(UTC) + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        total = 0.0
        t = now
        while t < end:  # walk hour boundaries
            nxt = min((t + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0), end)
            seconds = (nxt - t).total_seconds()
            total += seconds * (self.peak_weight if self._is_peak(t) else 1.0)
            t = nxt
        return total, self._is_peak(now)

    def next_interval(self, now: datetime) -> float:
        """Seconds to wait before the next call."""
        remaining_calls = self.remaining(now) // self.cost_per_call
        weighted, peak = self._weighted_seconds_left(now)
        if remaining_calls <= 0:
            end = (now.astimezone(UTC) + timedelta(days=1)).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            return max((end - now).total_seconds(), self.min_interval_s)
        # weighted seconds per call; a peak second counts `peak_weight` times
        per_call = weighted / remaining_calls
        interval = per_call / (self.peak_weight if peak else 1.0)
        return max(interval, self.min_interval_s)
