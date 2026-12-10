"""WGS84 <-> Swiss LV95 (EPSG:2056) projection (SW-020).

LV95 is a metric plane: x = easting (E), y = northing (N), in meters. Over Switzerland the
difference between grid north and true north (meridian convergence) is below ~1.5 degrees.
We correct headings for it so that velocity vectors are expressed in the grid frame.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np
from numpy.typing import ArrayLike, NDArray
from pyproj import Proj, Transformer

FloatArray = NDArray[np.float64]


@lru_cache(maxsize=1)
def _to_lv95() -> Transformer:
    return Transformer.from_crs("EPSG:4326", "EPSG:2056", always_xy=True)


@lru_cache(maxsize=1)
def _to_wgs84() -> Transformer:
    return Transformer.from_crs("EPSG:2056", "EPSG:4326", always_xy=True)


@lru_cache(maxsize=1)
def _lv95_proj() -> Proj:
    return Proj("EPSG:2056")


def wgs84_to_lv95(lat: ArrayLike, lon: ArrayLike) -> tuple[FloatArray, FloatArray]:
    """Return (x_east, y_north) in meters."""
    x, y = _to_lv95().transform(np.asarray(lon, dtype=float), np.asarray(lat, dtype=float))
    return np.asarray(x, dtype=float), np.asarray(y, dtype=float)


def lv95_to_wgs84(x: ArrayLike, y: ArrayLike) -> tuple[FloatArray, FloatArray]:
    """Return (lat, lon) in degrees."""
    lon, lat = _to_wgs84().transform(np.asarray(x, dtype=float), np.asarray(y, dtype=float))
    return np.asarray(lat, dtype=float), np.asarray(lon, dtype=float)


def meridian_convergence_deg(lat: ArrayLike, lon: ArrayLike) -> FloatArray:
    """Angle (degrees) from true north to grid north at the given points."""
    factors = _lv95_proj().get_factors(np.asarray(lon, dtype=float), np.asarray(lat, dtype=float))
    return np.asarray(factors.meridian_convergence, dtype=float)


def true_to_grid_heading(track_deg: ArrayLike, lat: ArrayLike, lon: ArrayLike) -> FloatArray:
    """Convert a true-north heading to a grid-north heading."""
    grid = np.asarray(track_deg, dtype=float) - meridian_convergence_deg(lat, lon)
    return np.mod(grid, 360.0)
