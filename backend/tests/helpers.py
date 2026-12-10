"""Helpers to build reports from trajectories expressed in the LV95 plane."""

from __future__ import annotations

import math

from sepwatch.geo.projection import lv95_to_wgs84, meridian_convergence_deg
from sepwatch.models import StateVector

# Somewhere above the Swiss plateau
X0, Y0 = 2_600_000.0, 1_200_000.0


def make_sv(
    icao: str,
    t: float,
    x: float,
    y: float,
    z: float,
    vx: float,
    vy: float,
    vz: float = 0.0,
    callsign: str | None = None,
) -> StateVector:
    lat, lon = lv95_to_wgs84(x, y)
    grid_hdg = math.degrees(math.atan2(vx, vy))
    true_hdg = (grid_hdg + float(meridian_convergence_deg(lat, lon))) % 360
    return StateVector(
        icao24=icao,
        callsign=callsign or icao.upper(),
        t=t,
        lat=float(lat),
        lon=float(lon),
        baro_alt_m=z,
        geo_alt_m=z,
        gs_ms=math.hypot(vx, vy),
        track_deg=true_hdg,
        vrate_ms=vz,
        on_ground=False,
        last_contact=t,
    )
