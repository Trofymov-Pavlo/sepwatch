"""Airspace zones with their own horizontal separation minimum (SW-056).

Zones come from a GeoJSON FeatureCollection of Polygon / MultiPolygon features, each with a
`sep_h_nm` property (and an optional `name`). Outside every zone the default minimum applies;
where zones overlap, the smallest minimum of the zones that contain the point applies.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from sepwatch.geo.projection import wgs84_to_lv95

FloatArray = NDArray[np.float64]


@dataclass(frozen=True)
class Zone:
    name: str
    sep_h_nm: float
    ring: FloatArray  # (V, 2) LV95 meters, open ring (the first point is not repeated)
    lonlat: list[list[float]]  # the same ring in WGS84 [lon, lat], for display

    def contains(self, xy: FloatArray) -> NDArray[np.bool_]:
        """Even-odd rule, vectorized over the points xy (N, 2)."""
        x, y = xy[:, 0:1], xy[:, 1:2]
        x1, y1 = self.ring[:, 0][None, :], self.ring[:, 1][None, :]
        x2, y2 = np.roll(self.ring[:, 0], -1)[None, :], np.roll(self.ring[:, 1], -1)[None, :]
        straddles = (y1 > y) != (y2 > y)
        with np.errstate(divide="ignore", invalid="ignore"):
            x_at_y = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
        crossings = np.sum(straddles & (x < x_at_y), axis=1)
        return np.asarray(crossings % 2 == 1)


class ZoneMap:
    def __init__(self, zones: Sequence[Zone] = ()) -> None:
        self.zones = tuple(zones)

    @property
    def max_sep_h_nm(self) -> float:
        return max((z.sep_h_nm for z in self.zones), default=0.0)

    def sep_h_nm_at(self, xy: FloatArray, default_nm: float) -> FloatArray:
        """Horizontal minimum (NM) that applies at each LV95 point xy (N, 2)."""
        out = np.full(len(xy), default_nm, dtype=float)
        inside_any = np.zeros(len(xy), dtype=bool)
        for z in self.zones:
            inside = z.contains(xy)
            out = np.where(inside & inside_any, np.minimum(out, z.sep_h_nm), out)
            out = np.where(inside & ~inside_any, z.sep_h_nm, out)
            inside_any |= inside
        return out

    def payload(self) -> list[dict[str, Any]]:
        return [{"name": z.name, "sep_h_nm": z.sep_h_nm, "polygon": z.lonlat} for z in self.zones]

    @classmethod
    def from_geojson(cls, data: dict[str, Any]) -> ZoneMap:
        if data.get("type") != "FeatureCollection":
            raise ValueError("zones: expected a GeoJSON FeatureCollection")
        zones: list[Zone] = []
        for n, feature in enumerate(data.get("features", [])):
            props = feature.get("properties") or {}
            name = str(props.get("name", f"zone {n + 1}"))
            sep = props.get("sep_h_nm")
            if isinstance(sep, bool) or not isinstance(sep, int | float) or sep <= 0:
                raise ValueError(f"zones: {name!r} needs a positive numeric 'sep_h_nm' property")
            geom = feature.get("geometry") or {}
            if geom.get("type") == "Polygon":
                polygons = [geom["coordinates"]]
            elif geom.get("type") == "MultiPolygon":
                polygons = geom["coordinates"]
            else:
                raise ValueError(f"zones: {name!r} must be a Polygon or a MultiPolygon")
            for rings in polygons:
                if len(rings) != 1:
                    raise ValueError(f"zones: {name!r} has a hole, which is not supported")
                zones.append(_zone(name, float(sep), rings[0]))
        return cls(zones)

    @classmethod
    def from_file(cls, path: Path) -> ZoneMap:
        try:
            return cls.from_geojson(json.loads(path.read_text()))
        except (OSError, json.JSONDecodeError) as e:
            raise ValueError(f"zones: cannot read {path}: {e}") from e


def _zone(name: str, sep_h_nm: float, coords: list[list[float]]) -> Zone:
    pts = [(float(c[0]), float(c[1])) for c in coords]
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    if len(pts) < 3:
        raise ValueError(f"zones: {name!r} needs at least 3 distinct points")
    lon, lat = np.array([p[0] for p in pts]), np.array([p[1] for p in pts])
    x, y = wgs84_to_lv95(lat, lon)
    return Zone(name, sep_h_nm, np.column_stack([x, y]), [[float(a), float(b)] for a, b in pts])
