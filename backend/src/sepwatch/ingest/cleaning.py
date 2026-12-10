"""Filtering of raw reports (SW-014)."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field

from sepwatch.geo.units import M_PER_NM, MS_PER_KT
from sepwatch.models import StateVector

MAX_AGE_S = 30.0
MIN_ALT_M = -300.0
MAX_ALT_M = 20_000.0
MAX_IMPLIED_SPEED_MS = 1200.0 * MS_PER_KT


@dataclass
class Cleaner:
    """Stateful filter: remembers the last accepted position of each aircraft for jump checks."""

    keep_on_ground: bool = False
    rejections: Counter[str] = field(default_factory=Counter)
    _last: dict[str, StateVector] = field(default_factory=dict)

    def reason(self, sv: StateVector, now: float) -> str | None:
        if sv.lat is None or sv.lon is None or (sv.lat == 0.0 and sv.lon == 0.0):
            return "no_position"
        if sv.on_ground and not self.keep_on_ground:
            return "on_ground"
        contact = sv.last_contact if sv.last_contact is not None else sv.t
        if now - contact > MAX_AGE_S:
            return "stale"
        alt = sv.alt_m
        if alt is None:
            return "no_altitude"
        if not (MIN_ALT_M <= alt <= MAX_ALT_M):
            return "bad_altitude"
        prev = self._last.get(sv.icao24)
        if prev is not None and sv.t > prev.t:
            # quick planar approximation is enough to catch gross jumps
            dlat = (sv.lat - prev.lat) * 60.0 * M_PER_NM
            dlon = (sv.lon - prev.lon) * 60.0 * M_PER_NM * math.cos(math.radians(sv.lat))
            speed = math.hypot(dlat, dlon) / (sv.t - prev.t)
            if speed > MAX_IMPLIED_SPEED_MS:
                return "position_jump"
        return None

    def filter(self, states: list[StateVector], now: float) -> list[StateVector]:
        kept: list[StateVector] = []
        for sv in states:
            r = self.reason(sv, now)
            if r is None:
                kept.append(sv)
                self._last[sv.icao24] = sv
            else:
                self.rejections[r] += 1
        # forget aircraft not seen for a long time (bounded memory)
        cutoff = now - 600.0
        for k in [k for k, v in self._last.items() if v.t < cutoff]:
            del self._last[k]
        return kept
