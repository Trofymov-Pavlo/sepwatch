import json
from pathlib import Path

import numpy as np
import pytest

from sepwatch.geo.projection import lv95_to_wgs84
from sepwatch.geo.zones import Zone, ZoneMap

SQUARE = np.array([[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0]])


def zone(sep: float, ring: np.ndarray = SQUARE, name: str = "z") -> Zone:
    return Zone(name, sep, ring, [])


def test_point_in_polygon() -> None:
    pts = np.array([[5.0, 5.0], [11.0, 5.0], [-1.0, 5.0], [5.0, 11.0], [5.0, -1.0], [9.9, 0.1]])
    assert zone(3.0).contains(pts).tolist() == [True, False, False, False, False, True]


def test_concave_polygon() -> None:
    ell = np.array([[0.0, 0.0], [10.0, 0.0], [10.0, 4.0], [4.0, 4.0], [4.0, 10.0], [0.0, 10.0]])
    pts = np.array([[2.0, 8.0], [8.0, 2.0], [8.0, 8.0]])  # the last one is in the notch
    assert zone(3.0, ell).contains(pts).tolist() == [True, True, False]


def test_minimum_outside_inside_and_overlap() -> None:
    inner = np.array([[4.0, 4.0], [6.0, 4.0], [6.0, 6.0], [4.0, 6.0]])
    zm = ZoneMap([zone(4.0), zone(3.0, inner), zone(8.0, inner + 100.0)])
    pts = np.array([[1.0, 1.0], [5.0, 5.0], [50.0, 50.0], [105.0, 105.0]])
    # outer only, inner and outer overlap (smallest wins), nowhere, a zone larger than default
    assert zm.sep_h_nm_at(pts, default_nm=5.0).tolist() == [4.0, 3.0, 5.0, 8.0]
    assert zm.max_sep_h_nm == 8.0
    assert ZoneMap().max_sep_h_nm == 0.0
    assert ZoneMap().sep_h_nm_at(pts, 5.0).tolist() == [5.0] * 4


def feature(sep: object = 3.0, geometry: dict | None = None) -> dict:
    ring = [[6.0, 46.0], [6.5, 46.0], [6.5, 46.5], [6.0, 46.5], [6.0, 46.0]]
    return {
        "type": "Feature",
        "properties": {"name": "TMA", "sep_h_nm": sep},
        "geometry": geometry or {"type": "Polygon", "coordinates": [ring]},
    }


def collection(*features: dict) -> dict:
    return {"type": "FeatureCollection", "features": list(features)}


def test_geojson_is_projected_to_lv95() -> None:
    zm = ZoneMap.from_geojson(collection(feature()))
    (z,) = zm.zones
    assert len(z.ring) == 4  # the closing point is dropped
    assert z.name == "TMA" and z.sep_h_nm == 3.0
    lat, lon = lv95_to_wgs84(z.ring[:, 0], z.ring[:, 1])
    assert lon.tolist() == pytest.approx([6.0, 6.5, 6.5, 6.0], abs=1e-6)
    assert lat.tolist() == pytest.approx([46.0, 46.0, 46.5, 46.5], abs=1e-6)
    assert zm.payload()[0]["polygon"][0] == [6.0, 46.0]


def test_geojson_multipolygon_and_file(tmp_path: Path) -> None:
    ring = [[7.0, 46.0], [7.5, 46.0], [7.5, 46.5], [7.0, 46.0]]
    multi = {"type": "MultiPolygon", "coordinates": [[ring], [ring]]}
    path = tmp_path / "zones.geojson"
    path.write_text(json.dumps(collection(feature(geometry=multi))))
    assert len(ZoneMap.from_file(path).zones) == 2


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"type": "Feature"}, "FeatureCollection"),
        (collection(feature(sep=None)), "sep_h_nm"),
        (collection(feature(sep=-1)), "sep_h_nm"),
        (collection(feature(sep="3")), "sep_h_nm"),
        (collection(feature(geometry={"type": "Point", "coordinates": [6.0, 46.0]})), "Polygon"),
        (
            collection(
                feature(geometry={"type": "Polygon", "coordinates": [[[6, 46], [7, 46]]] * 2})
            ),
            "hole",
        ),
        (
            collection(feature(geometry={"type": "Polygon", "coordinates": [[[6, 46], [7, 46]]]})),
            "3 distinct",
        ),
    ],
)
def test_invalid_geojson_is_refused_with_a_clear_message(data: dict, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        ZoneMap.from_geojson(data)


def test_missing_or_broken_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="cannot read"):
        ZoneMap.from_file(tmp_path / "nope.geojson")
    bad = tmp_path / "bad.geojson"
    bad.write_text("{not json")
    with pytest.raises(ValueError, match="cannot read"):
        ZoneMap.from_file(bad)
