import json
from pathlib import Path

import numpy as np
import pytest

from sepwatch.ml.inject import inject_day
from sepwatch.models import Batch
from sepwatch.storage.parquet import read_dir, write_batches
from tests.helpers import X0, Y0, make_sv

SPEED = 200.0


@pytest.fixture
def day(tmp_path: Path) -> Path:
    """Eight straight flights through the same area, ten minutes apart: no conflict at all."""
    batches = []
    for k in range(720):
        t = 1_000_000.0 + k * 10.0
        states = []
        for n in range(8):
            age = t - (1_000_000.0 + n * 600.0)
            if 0 <= age <= 1200:
                heading = np.radians(45.0 * n)
                vx, vy = SPEED * np.sin(heading), SPEED * np.cos(heading)
                x, y = X0 + vx * (age - 600), Y0 + vy * (age - 600)
                states.append(make_sv(f"f{n}", t, x, y, 10_000.0, vx, vy))
        batches.append(Batch(t, states))
    write_batches(batches, tmp_path / "day1" / "traffic.parquet")
    return tmp_path / "day1"


def _min_distance_nm(path: Path, a: str, b: str) -> float:
    from sepwatch.geo.projection import wgs84_to_lv95

    df = read_dir(path)
    pa = df.filter(df["icao24"] == a)
    j = pa.join(df.filter(df["icao24"] == b), on="batch_t", suffix="_b")
    xa, ya = wgs84_to_lv95(j["lat"].to_numpy(), j["lon"].to_numpy())
    xb, yb = wgs84_to_lv95(j["lat_b"].to_numpy(), j["lon_b"].to_numpy())
    return float(np.hypot(xa - xb, ya - yb).min() / 1852.0)


def test_injected_pairs_have_the_announced_separation(day: Path, tmp_path: Path) -> None:
    out = tmp_path / "out"
    done = inject_day(day, out, n_conflicts=2, n_near=2, seed=1)
    assert sorted(i.is_conflict for i in done) == [False, False, True, True]
    assert len({x for i in done for x in (i.a, i.b)}) == 8  # each flight used once
    for i in done:
        measured = _min_distance_nm(out, i.a, i.b)
        assert measured == pytest.approx(i.miss_nm, abs=0.01)
        assert measured < 5.0 if i.is_conflict else 5.0 < measured <= 8.0
    assert len(json.loads((out / "truth.json").read_text())["injected"]) == 4


def test_injection_is_reproducible_and_keeps_flight_paths(day: Path, tmp_path: Path) -> None:
    a = inject_day(day, tmp_path / "a", n_conflicts=2, n_near=1, seed=7)
    b = inject_day(day, tmp_path / "b", n_conflicts=2, n_near=1, seed=7)
    assert a == b
    before, after = read_dir(day), read_dir(tmp_path / "a")
    moved = a[0].b
    old = before.filter(before["icao24"] == moved)
    new = after.filter(after["icao24"] == moved)
    assert set(new["lat"].to_list()) <= set(old["lat"].to_list())
    assert new["t"].to_numpy()[0] - old["t"].to_numpy()[0] != 0.0 or a[0].shift_s == 0.0
