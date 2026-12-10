"""Synthetic Swiss air traffic with injected conflicts (SW-080, SW-016).

Used for the demo when no OpenSky data is available yet, for end-to-end tests and for
controlled evaluation. Aircraft fly in the LV95 plane with simple but plausible kinematics:
bounded turn rate (3 deg/s), speed limited to 250 kt below FL100, climb and descent rates,
semicircular cruise levels (eastbound odd, westbound even) like real airspace. Reports carry
ADS-B-like noise, irregular timing and dropouts.

Injected conflicts are pairs of overflights at the same level, timed to pass the same point
at the same time with a lateral miss distance below 5 NM. The ground truth is written next
to the data (truth.json).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from sepwatch.geo.projection import lv95_to_wgs84, meridian_convergence_deg, wgs84_to_lv95
from sepwatch.geo.units import M_PER_FT, M_PER_NM
from sepwatch.models import Batch, StateVector
from sepwatch.storage.parquet import write_batches

# Approximate LV95 extent of the area of interest (slightly larger than Switzerland)
XMIN, XMAX = 2_470_000.0, 2_850_000.0
YMIN, YMAX = 1_060_000.0, 1_310_000.0

AIRPORTS = {  # lat, lon, elevation m
    "LSZH": (47.4647, 8.5492, 432.0),
    "LSGG": (46.2381, 6.1090, 411.0),
}
FIXES = {  # navigation points used by the route network (approximate)
    "TRA": (47.6908, 8.4372),
    "HOC": (47.4703, 7.6656),
    "WIL": (47.1781, 8.1158),
    "SPR": (46.7400, 7.5000),
    "PAS": (46.6200, 6.9200),
    "GVA": (46.2500, 6.1300),
    "KLO": (47.4580, 8.5460),
    "RLP": (46.3400, 8.7900),
    "SUL": (46.9000, 9.5300),
    "AKA": (47.3500, 9.3000),
}
AIRLINES = ["SWR", "EZS", "DLH", "AFR", "BAW", "KLM", "AUA", "EDW", "RYR", "THY", "UAE"]

G_TURN = math.radians(3.0)  # rad/s
DT = 1.0
CYCLE_S = 10.0


def _xy(lat: float, lon: float) -> tuple[float, float]:
    x, y = wgs84_to_lv95(lat, lon)
    return float(x), float(y)


FIX_XY = {k: _xy(*v) for k, v in FIXES.items()}
APT_XY = {k: (*_xy(v[0], v[1]), v[2]) for k, v in AIRPORTS.items()}


def _on_the_way(
    rng: np.random.Generator, a: tuple[float, float], b: tuple[float, float], min_dist: float = 0.0
) -> tuple[float, float] | None:
    """A random fix whose detour between a and b stays small (< 15 % longer), like an airway."""
    direct = math.hypot(b[0] - a[0], b[1] - a[1])
    ok = [
        f
        for f in FIX_XY.values()
        if math.hypot(f[0] - a[0], f[1] - a[1]) > min_dist
        and math.hypot(f[0] - a[0], f[1] - a[1]) + math.hypot(b[0] - f[0], b[1] - f[1])
        < 1.15 * direct
    ]
    return ok[int(rng.integers(len(ok)))] if ok else None


@dataclass
class Plan:
    """What an aircraft wants to do."""

    icao24: str
    callsign: str
    spawn_t: float
    start: tuple[float, float, float]
    heading: float  # rad, from grid north
    speed: float
    waypoints: list[tuple[float, float]]
    cruise_alt: float
    climb_rate: float = 12.0
    descent_rate: float = 9.0
    arrival: tuple[float, float, float] | None = None  # airport x, y, elevation
    kind: str = "overflight"


@dataclass
class Flight:
    plan: Plan
    t: np.ndarray = field(default_factory=lambda: np.zeros(0))
    x: np.ndarray = field(default_factory=lambda: np.zeros(0))
    y: np.ndarray = field(default_factory=lambda: np.zeros(0))
    z: np.ndarray = field(default_factory=lambda: np.zeros(0))
    vx: np.ndarray = field(default_factory=lambda: np.zeros(0))
    vy: np.ndarray = field(default_factory=lambda: np.zeros(0))
    vz: np.ndarray = field(default_factory=lambda: np.zeros(0))


def _inside(x: float, y: float, margin: float = 0.0) -> bool:
    return XMIN - margin <= x <= XMAX + margin and YMIN - margin <= y <= YMAX + margin


def _wrap(a: float) -> float:
    return (a + math.pi) % (2 * math.pi) - math.pi


def fly(plan: Plan, t_end: float, max_duration: float = 3600.0) -> Flight:
    """Integrate the flight with 1 s steps until it lands, leaves the area or t_end."""
    x, y, z = plan.start
    hdg, spd = plan.heading, plan.speed
    wps = list(plan.waypoints)
    ts, xs, ys, zs, vxs, vys, vzs = [], [], [], [], [], [], []
    t = plan.spawn_t
    entered = False
    while t <= min(t_end, plan.spawn_t + max_duration):
        # lateral guidance: turn toward the next waypoint at most 3 deg/s
        if wps:
            wx, wy = wps[0]
            if math.hypot(wx - x, wy - y) < 3000.0:
                wps.pop(0)
                continue
            target = math.atan2(wx - x, wy - y)
            hdg += float(np.clip(_wrap(target - hdg), -G_TURN * DT, G_TURN * DT))
        # vertical guidance
        if plan.arrival is not None:
            ax, ay, elev = plan.arrival
            dist = math.hypot(ax - x, ay - y)
            if dist < 4000.0 and z < elev + 600:
                break  # landed
            target_alt = min(plan.cruise_alt, elev + 0.052 * dist)  # ~3 deg path
        else:
            target_alt = plan.cruise_alt
        dz = target_alt - z
        rate = plan.climb_rate if dz > 0 else plan.descent_rate
        vz = float(np.clip(dz / 20.0, -rate, rate))
        # speed: 250 kt below FL100, cruise speed above
        max_spd = 128.0 if z < 3048 else plan.speed
        if plan.arrival is not None and z < 1500:
            max_spd = 80.0
        spd += float(np.clip(max_spd - spd, -1.0, 1.5)) * DT
        vx, vy = spd * math.sin(hdg), spd * math.cos(hdg)
        ts.append(t)
        xs.append(x)
        ys.append(y)
        zs.append(z)
        vxs.append(vx)
        vys.append(vy)
        vzs.append(vz)
        x, y, z = x + vx * DT, y + vy * DT, z + vz * DT
        t += DT
        inside = _inside(x, y, margin=20_000.0)
        entered = entered or inside
        if entered and not inside:
            break
    return Flight(plan, *(np.array(a) for a in (ts, xs, ys, zs, vxs, vys, vzs)))


class Generator:
    def __init__(self, seed: int, t0: float, duration_s: float) -> None:
        self.rng = np.random.default_rng(seed)
        self.t0 = t0
        self.duration = duration_s
        self.used_icao: set[str] = set()

    # ------------------------------------------------------------ identities
    def _icao(self) -> str:
        while True:
            v = f"{int(self.rng.integers(0x300000, 0x500000)):06x}"
            if v not in self.used_icao:
                self.used_icao.add(v)
                return v

    def _callsign(self) -> str:
        return f"{self.rng.choice(AIRLINES)}{int(self.rng.integers(10, 9999))}"

    def _edge_point(self) -> tuple[float, float]:
        side = int(self.rng.integers(4))
        u = float(self.rng.uniform(0.1, 0.9))
        if side == 0:
            return XMIN, YMIN + u * (YMAX - YMIN)
        if side == 1:
            return XMAX, YMIN + u * (YMAX - YMIN)
        if side == 2:
            return XMIN + u * (XMAX - XMIN), YMIN
        return XMIN + u * (XMAX - XMIN), YMAX

    @staticmethod
    def _semicircular_level(heading: float, rng: np.random.Generator) -> float:
        east = math.sin(heading) >= 0
        levels = [310, 330, 350, 370, 390] if east else [300, 320, 340, 360, 380]
        return float(rng.choice(levels)) * 100 * M_PER_FT

    # ------------------------------------------------------------ flight kinds
    def overflight(self, spawn_t: float) -> Plan:
        a, b = self._edge_point(), self._edge_point()
        while math.hypot(b[0] - a[0], b[1] - a[1]) < 150_000:
            b = self._edge_point()
        via = _on_the_way(self.rng, a, b)
        wps = [via, b] if via is not None else [b]
        hdg = math.atan2(wps[0][0] - a[0], wps[0][1] - a[1])
        alt = self._semicircular_level(math.atan2(b[0] - a[0], b[1] - a[1]), self.rng)
        spd = float(self.rng.uniform(215, 250))
        return Plan(self._icao(), self._callsign(), spawn_t, (a[0], a[1], alt), hdg, spd, wps, alt)

    def departure(self, spawn_t: float) -> Plan:
        apt = str(self.rng.choice(list(APT_XY)))
        ax, ay, elev = APT_XY[apt]
        exit_ = self._edge_point()
        via = _on_the_way(self.rng, (ax, ay), exit_, min_dist=30_000)
        wps = [via, exit_] if via is not None else [exit_]
        hdg = math.atan2(wps[0][0] - ax, wps[0][1] - ay)
        alt = self._semicircular_level(math.atan2(exit_[0] - ax, exit_[1] - ay), self.rng)
        alt = min(alt, float(self.rng.choice([250, 270, 290, 310, 330])) * 100 * M_PER_FT)
        start = (ax + 3000 * math.sin(hdg), ay + 3000 * math.cos(hdg), elev + 300)
        return Plan(
            self._icao(),
            self._callsign(),
            spawn_t,
            start,
            hdg,
            230.0,
            wps,
            alt,
            climb_rate=float(self.rng.uniform(9, 15)),
            kind="departure",
        )

    def arrival(self, spawn_t: float) -> Plan:
        apt = str(self.rng.choice(list(APT_XY)))
        ax, ay, elev = APT_XY[apt]
        entry = self._edge_point()
        hdg = math.atan2(ax - entry[0], ay - entry[1])
        alt = float(self.rng.choice([280, 300, 320, 340])) * 100 * M_PER_FT
        return Plan(
            self._icao(),
            self._callsign(),
            spawn_t,
            (entry[0], entry[1], alt),
            hdg,
            float(self.rng.uniform(210, 235)),
            [(ax, ay)],
            alt,
            descent_rate=float(self.rng.uniform(7, 11)),
            arrival=(ax, ay, elev),
            kind="arrival",
        )

    def conflict_pair(
        self, t_c: float, miss_nm: float, same_level: bool = True
    ) -> tuple[Plan, Plan, dict[str, object]]:
        """Two overflights crossing the same point at t_c, miss distance miss_nm."""
        px = float(self.rng.uniform(XMIN + 80_000, XMAX - 80_000))
        py = float(self.rng.uniform(YMIN + 60_000, YMAX - 60_000))
        h1 = float(self.rng.uniform(0, 2 * math.pi))
        h2 = h1 + math.radians(float(self.rng.uniform(40, 170))) * float(self.rng.choice([-1, 1]))
        alt = float(self.rng.choice([330, 350, 370])) * 100 * M_PER_FT
        alt2 = alt if same_level else alt + 2000 * M_PER_FT
        plans = []
        for k, (h, a) in enumerate(((h1, alt), (h2, alt2))):
            v = float(self.rng.uniform(220, 245))
            dx, dy = math.sin(h), math.cos(h)
            off = miss_nm * M_PER_NM if k == 1 else 0.0
            cx, cy = px + off * dy, py - off * dx  # perpendicular offset
            lead = min(float(self.rng.uniform(900, 1200)), self.t0 + self.duration)
            sx, sy = cx - dx * v * lead, cy - dy * v * lead
            ex, ey = cx + dx * 200_000, cy + dy * 200_000
            plans.append(
                Plan(
                    self._icao(),
                    self._callsign(),
                    t_c - lead,
                    (sx, sy, a),
                    h,
                    v,
                    [(ex, ey)],
                    a,
                    kind="injected",
                )
            )
        truth = {
            "a": plans[0].icao24,
            "b": plans[1].icao24,
            "t_crossing": t_c,
            "miss_nm": miss_nm,
            "vertical_ft": 0 if same_level else 2000,
            "is_conflict": bool(same_level and miss_nm < 5.0),
        }
        return plans[0], plans[1], truth


class Deconflictor:
    """Plays the role of air traffic control: a flight is accepted only if it keeps 5 NM /
    1000 ft from every accepted flight (checked every 5 s). Otherwise we try other cruise
    levels (+/- 2000 ft keeps the semicircular rule) and drop the flight if none works.
    Injected pairs are accepted first and only conflict with each other.
    """

    STEP = 5.0

    def __init__(self, t0: float, t_end: float) -> None:
        self.t0 = t0 - 1800.0
        self.grid = np.arange(self.t0, t_end + self.STEP, self.STEP)
        self.pos: list[np.ndarray] = []  # each (T, 3) with NaN when not airborne

    def _sample(self, f: Flight) -> np.ndarray:
        out = np.full((len(self.grid), 3), np.nan)
        if len(f.t) == 0:
            return out
        idx = np.round((self.grid - f.t[0]) / DT).astype(int)
        ok = (idx >= 0) & (idx < len(f.t))
        out[ok, 0], out[ok, 1], out[ok, 2] = f.x[idx[ok]], f.y[idx[ok]], f.z[idx[ok]]
        return out

    def conflicts(self, f: Flight) -> bool:
        if not self.pos:
            return False
        s = self._sample(f)
        alive = ~np.isnan(s[:, 0])
        if not alive.any():
            return False
        acc = np.stack(self.pos)[:, alive]  # (n, T', 3)
        d_h = np.hypot(acc[..., 0] - s[alive, 0], acc[..., 1] - s[alive, 1])
        d_v = np.abs(acc[..., 2] - s[alive, 2])
        with np.errstate(invalid="ignore"):
            # small buffer: real controllers keep a margin above the minima
            return bool(np.any((d_h < 6.0 * M_PER_NM) & (d_v < 1000 * M_PER_FT - 1)))

    def add(self, f: Flight) -> None:
        self.pos.append(self._sample(f))


def deconflict(plans: list[Plan], injected: list[Plan], t0: float, t_end: float) -> list[Flight]:
    dc = Deconflictor(t0, t_end)
    flights = [fly(p, t_end) for p in injected]
    for f in flights:
        dc.add(f)
    for p in plans:
        for delta_ft in (0, 2000, -2000, 4000, -4000):
            alt = p.cruise_alt + delta_ft * M_PER_FT
            if alt < 20_000 * M_PER_FT or alt > 41_000 * M_PER_FT:
                continue
            cand = replace(p, cruise_alt=alt)
            if p.kind == "overflight" or p.kind == "arrival":
                cand = replace(cand, start=(p.start[0], p.start[1], alt))
            f = fly(cand, t_end)
            if not dc.conflicts(f):
                dc.add(f)
                flights.append(f)
                break
    return flights


def to_batches(
    flights: list[Flight], t0: float, t_end: float, rng: np.random.Generator
) -> list[Batch]:
    """Sample flights every CYCLE_S seconds like OpenSky would: jitter, noise, dropouts."""
    by_time: dict[float, list[tuple[Flight, int, float]]] = {}
    for f in flights:
        if len(f.t) == 0:
            continue
        for bt in np.arange(t0, t_end + 1e-6, CYCLE_S):
            age = float(rng.uniform(0.0, 4.0))
            idx = round(bt - age - f.t[0])
            if (
                0 <= idx < len(f.t)
                and _inside(float(f.x[idx]), float(f.y[idx]))
                and rng.random() > 0.02
            ):
                by_time.setdefault(float(bt), []).append((f, idx, age))
    batches: list[Batch] = []
    for bt in sorted(by_time):
        items = by_time[bt]
        xs = np.array([f.x[i] for f, i, _ in items]) + rng.normal(0, 15, len(items))
        ys = np.array([f.y[i] for f, i, _ in items]) + rng.normal(0, 15, len(items))
        lat, lon = lv95_to_wgs84(xs, ys)
        conv = meridian_convergence_deg(lat, lon)
        states = []
        for k, (f, i, _age) in enumerate(items):
            z = round(f.z[i] / (25 * M_PER_FT)) * 25 * M_PER_FT
            gs = math.hypot(f.vx[i], f.vy[i]) + float(rng.normal(0, 0.5))
            trk = (
                math.degrees(math.atan2(f.vx[i], f.vy[i])) + conv[k] + float(rng.normal(0, 0.3))
            ) % 360
            vr = round(f.vz[i] / 0.32512) * 0.32512  # 64 ft/min steps
            states.append(
                StateVector(
                    icao24=f.plan.icao24,
                    callsign=f.plan.callsign,
                    t=float(f.t[i]),
                    lat=float(lat[k]),
                    lon=float(lon[k]),
                    baro_alt_m=z,
                    geo_alt_m=z + 60.0,
                    gs_ms=gs,
                    track_deg=trk,
                    vrate_ms=vr,
                    on_ground=False,
                    squawk="1000",
                    last_contact=float(f.t[i]),
                )
            )
        batches.append(Batch(t=bt, states=states))
    return batches


def generate(
    out: Path,
    hours: float = 2.0,
    seed: int = 42,
    n_conflicts: int = 12,
    start: datetime | None = None,
) -> Path:
    t0 = (start or datetime(2026, 12, 1, 7, 0, tzinfo=UTC)).timestamp()
    duration = hours * 3600.0
    t_end = t0 + duration
    g = Generator(seed, t0, duration)
    rng = g.rng
    plans: list[Plan] = []
    # warm start: traffic already present at t0, then a steady flow
    t = t0 - 1500.0
    while t < t_end:
        r = rng.random()
        if r < 0.55:
            plans.append(g.overflight(t))
        elif r < 0.8:
            plans.append(g.departure(t))
        else:
            plans.append(g.arrival(t))
        t += float(rng.exponential(12.0))
    truths = []
    injected: list[Plan] = []
    t_cs = np.sort(rng.uniform(t0 + 900, t_end - 300, n_conflicts))
    for k, t_c in enumerate(t_cs):
        kind = k % 3  # 2/3 real conflicts, 1/3 near misses that are NOT conflicts
        if kind < 2:
            a, b, truth = g.conflict_pair(float(t_c), float(rng.uniform(0.0, 3.5)))
        elif k % 2:
            a, b, truth = g.conflict_pair(float(t_c), float(rng.uniform(6.0, 8.0)))
        else:
            a, b, truth = g.conflict_pair(float(t_c), 1.0, same_level=False)
        injected += [a, b]
        truths.append(truth)

    flights = deconflict(plans, injected, t0, t_end)
    batches = to_batches(flights, t0, t_end, rng)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "synthetic.parquet"
    write_batches(batches, path)
    (out / "truth.json").write_text(
        json.dumps(
            {
                "seed": seed,
                "t0": t0,
                "t_end": t_end,
                "aircraft": len(flights),
                "dropped_by_atc": len(plans) + len(injected) - len(flights),
                "injected": truths,
            },
            indent=2,
        )
    )
    return path
