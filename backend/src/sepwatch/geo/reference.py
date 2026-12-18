"""Shared map data and the two airport anchors used for training and simulation."""

import json
from pathlib import Path
from typing import Any

from sepwatch.geo.projection import wgs84_to_lv95

REFERENCE: dict[str, Any] = json.loads(Path(__file__).with_suffix(".geojson").read_bytes())


def _anchors() -> dict[str, tuple[float, float, float]]:
    airports = {}
    for feature in REFERENCE["features"]:
        if feature["geometry"]["type"] == "Point":
            lon, lat = feature["geometry"]["coordinates"]
            airports[feature["properties"]["icao"]] = (lat, lon, feature["properties"])
    # Preserve the order of the simulator's seeded random choices and the GBM feature set.
    anchors = {}
    for code in ("LSZH", "LSGG"):
        lat, lon, props = airports[code]
        x, y = wgs84_to_lv95(lat, lon)
        anchors[code] = (float(x), float(y), float(props["elevation_m"]))
    return anchors


APT_XY = _anchors()
