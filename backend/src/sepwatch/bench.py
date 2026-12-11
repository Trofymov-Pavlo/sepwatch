"""Load test (SW-082): a synthetic sky with many more aircraft than Switzerland ever sees,
run through the real pipeline to check that one cycle stays well under the polling period.

Aircraft fly straight at random headings over the Swiss area, at the flight level the
semicircular rule gives their heading (odd levels eastbound, even levels westbound), as real
traffic does; three in ten are climbing or descending through the levels. There is no
deconfliction, so at 1500 aircraft the detector has far more conflicts to handle than it ever
will in practice.
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any

import numpy as np

from sepwatch.config import Settings
from sepwatch.geo.projection import lv95_to_wgs84, meridian_convergence_deg
from sepwatch.ingest.replay import ReplaySource
from sepwatch.models import Batch, StateVector
from sepwatch.pipeline import Pipeline

X_MIN, X_MAX = 2_490_000.0, 2_830_000.0
Y_MIN, Y_MAX = 1_080_000.0, 1_290_000.0
STAGES = ("clean", "track", "predict", "detect", "alerts", "serialize", "total")


def synthetic_sky(n: int, cycles: int, dt: float = 10.0, seed: int = 0) -> list[Batch]:
    rng = np.random.default_rng(seed)
    x = rng.uniform(X_MIN, X_MAX, n)
    y = rng.uniform(Y_MIN, Y_MAX, n)
    hdg = rng.uniform(0.0, 2 * math.pi, n)
    east = hdg < math.pi
    # thousands of feet: even levels (FL100..FL380) westbound, odd ones (FL110..FL390) eastbound
    kft = 2 * rng.integers(5, 20, n) + east.astype(int)
    z = kft * 1000 * 0.3048
    gs = rng.uniform(120.0, 250.0, n)
    vz = np.where(rng.random(n) < 0.3, rng.uniform(-10.0, 10.0, n), 0.0)
    vx, vy = gs * np.sin(hdg), gs * np.cos(hdg)
    ids = [f"{k:06x}" for k in range(n)]
    t0 = 1_800_000_000.0
    batches = []
    for c in range(cycles):
        t = t0 + c * dt
        xs, ys, zs = x + vx * c * dt, y + vy * c * dt, z + vz * c * dt
        lat, lon = lv95_to_wgs84(xs, ys)
        true_hdg = (np.degrees(hdg) + meridian_convergence_deg(lat, lon)) % 360
        batches.append(
            Batch(
                t,
                [
                    StateVector(
                        icao24=ids[k],
                        callsign=f"BCH{k:04d}",
                        t=t,
                        lat=float(lat[k]),
                        lon=float(lon[k]),
                        baro_alt_m=float(zs[k]),
                        geo_alt_m=float(zs[k]),
                        gs_ms=float(gs[k]),
                        track_deg=float(true_hdg[k]),
                        vrate_ms=float(vz[k]),
                        on_ground=False,
                        last_contact=t,
                    )
                    for k in range(n)
                ],
            )
        )
    return batches


def run(
    n: int, predictor: str, model_dir: Path, cycles: int = 30, threshold: float | None = None
) -> dict[str, Any]:
    batches = synthetic_sky(n, cycles)
    settings = Settings(
        predictor=predictor, model_dir=model_dir, conflict_probability_threshold=threshold
    )
    p = Pipeline(settings, ReplaySource(batches, speed=0))
    timings: dict[str, list[float]] = {s: [] for s in STAGES}
    candidates = []
    for k, b in enumerate(batches):
        t = time.perf_counter()
        snap = p.step(b)
        wall = (time.perf_counter() - t) * 1000
        if k < 3:  # tracks are not confirmed yet: nothing to predict
            continue
        for s in STAGES:
            timings[s].append(snap["stats"]["timings_ms"].get(s, wall))
        candidates.append(len(snap["alerts"]))
    label = predictor if threshold is None else f"{predictor} p>={threshold:g}"
    return {
        "predictor": label,
        "aircraft": n,
        "tracks": p.stats.tracks,
        "alerts_mean": round(float(np.mean(candidates)), 1),
        **{
            f"{s}_{q}": round(float(np.percentile(v, pc)), 1)
            for s, v in timings.items()
            for q, pc in (("p50", 50), ("p95", 95))
        },
    }


def report(
    model_dir: Path, sizes: tuple[int, ...] = (150, 500, 1500), cycles: int = 12
) -> list[dict[str, Any]]:
    rows = []
    for n in sizes:
        for predictor, th in (("cv", None), ("gbm", None), ("gbm", 0.5)):
            rows.append(run(n, predictor, model_dir, cycles=cycles, threshold=th))
    return rows
