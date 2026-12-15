"""Core domain types shared by the whole pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


@dataclass(frozen=True, slots=True)
class StateVector:
    """One ADS-B position report, normalized to SI units."""

    icao24: str
    callsign: str | None
    t: float  # unix seconds of the position
    lat: float
    lon: float
    baro_alt_m: float | None
    geo_alt_m: float | None
    gs_ms: float | None
    track_deg: float | None
    vrate_ms: float | None
    on_ground: bool
    squawk: str | None = None
    last_contact: float | None = None

    @property
    def alt_m(self) -> float | None:
        return self.baro_alt_m if self.baro_alt_m is not None else self.geo_alt_m


@dataclass(slots=True)
class Batch:
    """All reports received in one polling cycle."""

    t: float  # reference time of the cycle (unix seconds)
    states: list[StateVector] = field(default_factory=list)


class TrackStatus(StrEnum):
    TENTATIVE = "tentative"
    CONFIRMED = "confirmed"
    COASTING = "coasting"
    DROPPED = "dropped"


class FlightPhase(StrEnum):
    CLIMB = "climb"
    DESCENT = "descent"
    CRUISE = "cruise"
    LEVEL_LOW = "level_low"


class AlertLevel(StrEnum):
    STCA = "stca"
    MTCD = "mtcd"


class AlertStatus(StrEnum):
    PENDING = "pending"  # detected but not yet confirmed (hysteresis)
    NEW = "new"
    ONGOING = "ongoing"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"
