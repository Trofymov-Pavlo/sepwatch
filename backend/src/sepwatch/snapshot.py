"""Snapshot of one cycle, as sent to the clients (SW-064). Coordinates in WGS84 for display."""

from __future__ import annotations

from typing import Any

import numpy as np

from sepwatch.alerts.manager import Alert
from sepwatch.geo.projection import lv95_to_wgs84, meridian_convergence_deg
from sepwatch.geo.units import FPM_PER_MS, m_to_ft, ms_to_kt
from sepwatch.prediction.base import TrajectoryBatch
from sepwatch.tracking.tracker import Track

SCHEMA_VERSION = 1
TRAIL_S = 120.0
LEADER_HORIZONS = (60.0, 120.0, 300.0)


def _r(v: Any, n: int = 5) -> float:
    return round(float(v), n)


def tracks_payload(tracks: list[Track], t0: float, traj: TrajectoryBatch) -> list[dict[str, Any]]:
    if not tracks:
        return []
    states = np.stack([t.state_at(t0) for t in tracks])
    lat, lon = lv95_to_wgs84(states[:, 0], states[:, 1])
    conv = meridian_convergence_deg(lat, lon)
    # leader positions from the active predictor
    h_idx = [int(np.argmin(np.abs(traj.horizons - h))) for h in LEADER_HORIZONS]
    lead = traj.pos[:, h_idx, :]  # (N, L, 3)
    llat, llon = lv95_to_wgs84(lead[..., 0].ravel(), lead[..., 1].ravel())
    llat, llon = llat.reshape(lead.shape[:2]), llon.reshape(lead.shape[:2])
    out = []
    for k, tr in enumerate(tracks):
        trail = tr.trail(TRAIL_S)
        if trail:
            tla, tlo = lv95_to_wgs84([p[1] for p in trail], [p[2] for p in trail])
            trail_ll = [
                [_r(a), _r(b)] for a, b in zip(np.atleast_1d(tlo), np.atleast_1d(tla), strict=True)
            ]
        else:
            trail_ll = []
        vx, vy, vz = states[k, 3:]
        hdg_true = (np.degrees(np.arctan2(vx, vy)) + conv[k]) % 360
        out.append(
            {
                "id": tr.icao24,
                "cs": tr.callsign,
                "lat": _r(lat[k]),
                "lon": _r(lon[k]),
                "fl": round(float(m_to_ft(states[k, 2])) / 100.0),
                "gs": round(float(ms_to_kt(np.hypot(vx, vy)))),
                "hdg": round(float(hdg_true), 1),
                "vr": round(float(vz) * FPM_PER_MS),
                "phase": tr.phase.value,
                "status": tr.status.value,
                "trail": trail_ll,
                "lead": [[_r(llon[k, j]), _r(llat[k, j])] for j in range(len(LEADER_HORIZONS))],
            }
        )
    return out


def _ll(p: tuple[float, float, float]) -> list[float]:
    lat, lon = lv95_to_wgs84(p[0], p[1])
    return [_r(lon), _r(lat), round(float(m_to_ft(p[2])) / 100.0)]


def alert_payload(al: Alert, callsigns: dict[str, str | None]) -> dict[str, Any]:
    c = al.candidate
    return {
        "id": al.id,
        "a": al.a,
        "b": al.b,
        "cs_a": callsigns.get(al.a),
        "cs_b": callsigns.get(al.b),
        "level": al.level.value,
        "max_level": al.max_level.value,
        "status": al.status.value,
        "t_los": round(c.t_los, 1),
        "t_cpa": round(c.t_cpa, 1),
        "d_h_min_nm": round(c.d_h_min_nm, 2),
        "d_v_cpa_ft": round(c.d_v_cpa_ft),
        "d_h_now_nm": round(c.d_h_now_nm, 2),
        "d_v_now_ft": round(c.d_v_now_ft),
        "cpa_a": _ll(c.cpa_a),
        "cpa_b": _ll(c.cpa_b),
        "probability": None if c.probability is None else round(c.probability, 3),
        "first_seen": al.first_seen,
        "last_seen": al.last_seen,
        "outcome": al.outcome,
        "observed_min_h_nm": al.observed_min_h_nm,
    }
