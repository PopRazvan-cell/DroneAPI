"""Georeferencing tests for synthetic scenes."""

from __future__ import annotations

import json
from pathlib import Path

from shapely.geometry import Point, shape

from agridrone.mock.synthetic.georef import CENTER_LAT, CENTER_LON
from agridrone.mock.synthetic.scene import generate_scene


def test_parcel_contains_scene_center(tmp_path: Path) -> None:
    result = generate_scene("tiny", 4, tmp_path / "scene", overwrite=True)
    parcel = json.loads(result.files["parcel"].read_text(encoding="utf-8"))
    polygon = shape(parcel["features"][0]["geometry"])

    assert polygon.is_valid
    assert polygon.contains(Point(CENTER_LON, CENTER_LAT))

    scene = json.loads(result.files["scene"].read_text(encoding="utf-8"))
    min_lon, min_lat, max_lon, max_lat = scene["bbox_wgs84"]
    assert min_lon < CENTER_LON < max_lon
    assert min_lat < CENTER_LAT < max_lat
    assert scene["metrics"]["parcel_area_m2"] > 0
