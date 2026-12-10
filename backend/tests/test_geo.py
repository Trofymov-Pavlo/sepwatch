import time

import numpy as np
from hypothesis import given
from hypothesis import strategies as st
from pyproj import Geod

from sepwatch.geo.projection import lv95_to_wgs84, true_to_grid_heading, wgs84_to_lv95
from sepwatch.geo.units import (
    horizontal_distance_m,
    kt_to_ms,
    m_to_ft,
    ms_to_kt,
    nm_to_m,
    vertical_separation_m,
)

# Reference points (approximate airport reference points)
LSGG = (46.2381, 6.1090)  # Geneva
LSZH = (47.4647, 8.5492)  # Zurich


def test_roundtrip_precision() -> None:
    rng = np.random.default_rng(0)
    lat = rng.uniform(45.8, 47.9, 1000)
    lon = rng.uniform(5.9, 10.6, 1000)
    x, y = wgs84_to_lv95(lat, lon)
    lat2, lon2 = lv95_to_wgs84(x, y)
    # 1e-7 degree ~ 1 cm
    assert np.max(np.abs(lat - lat2)) < 1e-7
    assert np.max(np.abs(lon - lon2)) < 1e-7


def test_known_points_in_lv95_range() -> None:
    for lat, lon in (LSGG, LSZH):
        x, y = wgs84_to_lv95(lat, lon)
        assert 2_480_000 < float(x) < 2_840_000
        assert 1_070_000 < float(y) < 1_300_000


def test_projected_distance_matches_geodesic() -> None:
    geod = Geod(ellps="WGS84")
    _, _, d_geo = geod.inv(LSGG[1], LSGG[0], LSZH[1], LSZH[0])
    gx, gy = wgs84_to_lv95(*LSGG)
    zx, zy = wgs84_to_lv95(*LSZH)
    d_plane = float(np.hypot(zx - gx, zy - gy))
    assert abs(d_plane - d_geo) / d_geo < 1e-3


def test_grid_heading_correction() -> None:
    geod = Geod(ellps="WGS84")
    lat, lon = 46.5, 10.3  # east of the projection center: noticeable convergence
    for true_hdg in (0.0, 45.0, 90.0, 200.0):
        lon2, lat2, _ = geod.fwd(lon, lat, true_hdg, 5000.0)
        x1, y1 = wgs84_to_lv95(lat, lon)
        x2, y2 = wgs84_to_lv95(lat2, lon2)
        grid_az = np.degrees(np.arctan2(x2 - x1, y2 - y1)) % 360
        predicted = float(true_to_grid_heading(true_hdg, lat, lon))
        diff = (grid_az - predicted + 180) % 360 - 180
        assert abs(diff) < 0.05


def test_projection_speed() -> None:
    rng = np.random.default_rng(1)
    lat = rng.uniform(45.8, 47.9, 10_000)
    lon = rng.uniform(5.9, 10.6, 10_000)
    wgs84_to_lv95(lat, lon)  # warm-up
    t0 = time.perf_counter()
    wgs84_to_lv95(lat, lon)
    assert time.perf_counter() - t0 < 0.05


def test_unit_conversions() -> None:
    assert abs(float(m_to_ft(304.8)) - 1000.0) < 1e-6
    assert abs(float(nm_to_m(5)) - 9260.0) < 1e-9
    assert abs(float(ms_to_kt(kt_to_ms(450.0))) - 450.0) < 1e-9


coord = st.floats(-1e6, 1e6, allow_nan=False)
point = st.tuples(coord, coord, coord)


@given(point, point)
def test_distance_symmetric(a: tuple[float, float, float], b: tuple[float, float, float]) -> None:
    assert float(horizontal_distance_m(a, b)) == float(horizontal_distance_m(b, a))
    assert float(vertical_separation_m(a, b)) == float(vertical_separation_m(b, a))
    assert float(horizontal_distance_m(a, a)) == 0.0


@given(point, point, point)
def test_triangle_inequality(
    a: tuple[float, float, float], b: tuple[float, float, float], c: tuple[float, float, float]
) -> None:
    ab = float(horizontal_distance_m(a, b))
    bc = float(horizontal_distance_m(b, c))
    ac = float(horizontal_distance_m(a, c))
    assert ac <= ab + bc + 1e-6
