"""Track manager (SW-031), flight phase (SW-032) and turn rate (SW-033)."""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from sepwatch.geo.projection import true_to_grid_heading, wgs84_to_lv95
from sepwatch.geo.units import FPM_PER_MS, m_to_ft
from sepwatch.models import Batch, FlightPhase, StateVector, TrackStatus
from sepwatch.tracking.kalman import KalmanCV, KalmanParams

Vec = NDArray[np.float64]

CONFIRM_UPDATES = 3
HISTORY_S = 600.0
TURN_WINDOW_S = 40.0
MAX_TURN_RATE_DEG_S = 6.0
CLIMB_FPM = 500.0
CRUISE_FL = 245.0


@dataclass(frozen=True)
class TrackerParams:
    coast_after_s: float = 30.0  # live polling can be ~22 s apart off-peak
    drop_after_s: float = 90.0
    kalman: KalmanParams = field(default_factory=KalmanParams)


def classify_phase(vrate_ms: float, alt_m: float) -> FlightPhase:
    fpm = vrate_ms * FPM_PER_MS
    if fpm > CLIMB_FPM:
        return FlightPhase.CLIMB
    if fpm < -CLIMB_FPM:
        return FlightPhase.DESCENT
    if float(m_to_ft(alt_m)) / 100.0 >= CRUISE_FL:
        return FlightPhase.CRUISE
    return FlightPhase.LEVEL_LOW


def grid_heading_deg(vx: float, vy: float) -> float:
    return math.degrees(math.atan2(vx, vy)) % 360.0


@dataclass
class Track:
    icao24: str
    callsign: str | None
    kf: KalmanCV
    t: float  # time of the filter state (last update)
    first_seen: float = field(init=False)
    n_updates: int = 1
    status: TrackStatus = TrackStatus.TENTATIVE
    phase: FlightPhase = FlightPhase.LEVEL_LOW
    squawk: str | None = None
    # history of filtered states: (t, x, y, z, vx, vy, vz)
    history: deque[tuple[float, ...]] = field(default_factory=deque)
    _raw_phases: deque[FlightPhase] = field(default_factory=lambda: deque(maxlen=3))

    def __post_init__(self) -> None:
        self.first_seen = self.t

    # ------------------------------------------------------------------ derived values
    def state_at(self, t: float) -> Vec:
        return self.kf.state_at(t - self.t)

    @property
    def pos(self) -> Vec:
        return self.kf.x[:3]

    @property
    def vel(self) -> Vec:
        return self.kf.x[3:]

    @property
    def ground_speed_ms(self) -> float:
        return float(math.hypot(self.kf.x[3], self.kf.x[4]))

    @property
    def heading_deg(self) -> float:
        return grid_heading_deg(float(self.kf.x[3]), float(self.kf.x[4]))

    def turn_rate_deg_s(self) -> float:
        """Slope of the unwrapped heading over the last TURN_WINDOW_S seconds."""
        # Walk backwards over just the recent reports. Relative times avoid cancellation
        # at Unix timestamps. Closed-form least squares avoids an SVD per aircraft.
        n = 0
        sum_t = sum_h = sum_tt = sum_th = 0.0
        previous = angle = newest = 0.0
        for t, _, _, _, vx, vy, _ in reversed(self.history):
            if t < self.t - TURN_WINDOW_S:
                break
            heading = grid_heading_deg(vx, vy)
            if n == 0:
                newest = t
            else:
                delta = heading - previous
                if abs(delta) > 180.0:
                    delta -= math.copysign(360.0, delta)
                angle += delta
            previous = heading
            dt = t - newest
            n += 1
            sum_t += dt
            sum_h += angle
            sum_tt += dt * dt
            sum_th += dt * angle
        if n < 3 or -dt < 5.0:
            return 0.0
        slope = (n * sum_th - sum_t * sum_h) / (n * sum_tt - sum_t * sum_t)
        return min(MAX_TURN_RATE_DEG_S, max(-MAX_TURN_RATE_DEG_S, slope))

    def trail(self, since_s: float) -> list[tuple[float, float, float]]:
        """(t, x, y) of the recent history, for display."""
        return [(h[0], h[1], h[2]) for h in self.history if h[0] >= self.t - since_s]

    # ------------------------------------------------------------------ updates
    def _record(self) -> None:
        self.history.append((self.t, *map(float, self.kf.x)))
        while self.history and self.history[0][0] < self.t - HISTORY_S:
            self.history.popleft()

    def _update_phase(self) -> None:
        raw = classify_phase(float(self.kf.x[5]), float(self.kf.x[2]))
        self._raw_phases.append(raw)
        if self.n_updates == 1 or (len(self._raw_phases) == 3 and len(set(self._raw_phases)) == 1):
            self.phase = raw


def measurement(sv: StateVector) -> tuple[Vec, Vec | None]:
    """Return (position, full_state or None) in LV95 for a report."""
    x, y = wgs84_to_lv95(sv.lat, sv.lon)
    alt = sv.alt_m
    assert alt is not None
    pos = np.array([float(x), float(y), alt])
    if sv.gs_ms is None or sv.track_deg is None:
        return pos, None
    hdg = math.radians(float(true_to_grid_heading(sv.track_deg, sv.lat, sv.lon)))
    vz = sv.vrate_ms or 0.0
    full = np.array([*pos, sv.gs_ms * math.sin(hdg), sv.gs_ms * math.cos(hdg), vz])
    return pos, full


class Tracker:
    def __init__(self, params: TrackerParams | None = None) -> None:
        self.params = params or TrackerParams()
        self.tracks: dict[str, Track] = {}
        self.t = 0.0

    def _new_track(self, sv: StateVector, pos: Vec, full: Vec | None) -> Track:
        x0 = full if full is not None else np.array([*pos, 0.0, 0.0, 0.0])
        kf = KalmanCV(x0, self.params.kalman)
        if full is not None:
            kf.P[3:5, 3:5] = np.eye(2) * self.params.kalman.sigma_vel_h**2
            kf.P[5, 5] = self.params.kalman.sigma_vel_v**2
        tr = Track(sv.icao24, sv.callsign, kf, sv.t, squawk=sv.squawk)
        tr._record()
        tr._update_phase()
        return tr

    def update(self, batch: Batch) -> list[Track]:
        """Ingest a batch and return the tracks usable for prediction (confirmed + coasting)."""
        self.t = max(self.t, batch.t)
        for sv in batch.states:
            if sv.alt_m is None:
                continue
            pos, full = measurement(sv)
            tr = self.tracks.get(sv.icao24)
            if tr is None:
                self.tracks[sv.icao24] = self._new_track(sv, pos, full)
                continue
            if sv.t <= tr.t:  # duplicate or out-of-order report
                continue
            tr.kf.predict(sv.t - tr.t)
            tr.kf.update(full if full is not None else pos)
            tr.t = sv.t
            tr.n_updates += 1
            tr.callsign = sv.callsign or tr.callsign
            tr.squawk = sv.squawk or tr.squawk
            tr._record()
            tr._update_phase()
        self._refresh_status()
        return self.active()

    def _refresh_status(self) -> None:
        p = self.params
        for k in list(self.tracks):
            tr = self.tracks[k]
            age = self.t - tr.t
            if age > p.drop_after_s:
                tr.status = TrackStatus.DROPPED
                del self.tracks[k]
            elif tr.n_updates < CONFIRM_UPDATES:
                tr.status = TrackStatus.TENTATIVE
            elif age > p.coast_after_s:
                tr.status = TrackStatus.COASTING
            else:
                tr.status = TrackStatus.CONFIRMED

    def active(self) -> list[Track]:
        ok = (TrackStatus.CONFIRMED, TrackStatus.COASTING)
        return [t for t in self.tracks.values() if t.status in ok]
