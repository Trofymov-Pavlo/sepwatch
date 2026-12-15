"""Unit conversions and vectorized distances (SW-021)."""

from __future__ import annotations

import numpy as np
from numpy.typing import ArrayLike, NDArray

FT_PER_M = 3.280839895
M_PER_FT = 0.3048
M_PER_NM = 1852.0
KT_PER_MS = 1.0 / 0.514444
MS_PER_KT = 0.514444
FPM_PER_MS = FT_PER_M * 60.0

FloatArray = NDArray[np.float64]


def m_to_ft(x: ArrayLike) -> FloatArray:
    return np.asarray(x, dtype=float) * FT_PER_M


def ft_to_m(x: ArrayLike) -> FloatArray:
    return np.asarray(x, dtype=float) * M_PER_FT


def m_to_nm(x: ArrayLike) -> FloatArray:
    return np.asarray(x, dtype=float) / M_PER_NM


def nm_to_m(x: ArrayLike) -> FloatArray:
    return np.asarray(x, dtype=float) * M_PER_NM


def ms_to_kt(x: ArrayLike) -> FloatArray:
    return np.asarray(x, dtype=float) * KT_PER_MS


def kt_to_ms(x: ArrayLike) -> FloatArray:
    return np.asarray(x, dtype=float) * MS_PER_KT


def horizontal_distance_m(a: ArrayLike, b: ArrayLike) -> FloatArray:
    """Euclidean horizontal distance between (..., >=2) arrays of planar coordinates in meters."""
    a_arr = np.asarray(a, dtype=float)
    b_arr = np.asarray(b, dtype=float)
    d: FloatArray = np.hypot(a_arr[..., 0] - b_arr[..., 0], a_arr[..., 1] - b_arr[..., 1])
    return d


def vertical_separation_m(a: ArrayLike, b: ArrayLike) -> FloatArray:
    """Absolute vertical separation between (..., 3) arrays in meters."""
    a_arr = np.asarray(a, dtype=float)
    b_arr = np.asarray(b, dtype=float)
    d: FloatArray = np.abs(a_arr[..., 2] - b_arr[..., 2])
    return d


def flight_level(alt_m: ArrayLike) -> FloatArray:
    """Altitude in meters -> flight level (hundreds of feet)."""
    fl: FloatArray = m_to_ft(alt_m) / 100.0
    return fl
