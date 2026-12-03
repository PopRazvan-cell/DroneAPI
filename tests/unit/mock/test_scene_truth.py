"""Ground-truth metrics must match the generated mask and gap polygons."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import rasterio

from agridrone.mock.synthetic.scene import generate_scene


def test_water_pct_matches_truth_mask(tmp_path: Path) -> None:
    result = generate_scene("tiny", 1, tmp_path / "scene", overwrite=True)
    with rasterio.open(result.files["truth_mask"]) as dataset:
        mask = dataset.read(1)
        gsd = dataset.res[0]

    scene = json.loads(result.files["scene"].read_text(encoding="utf-8"))
    parcel_area = scene["parcel_area_m2"]
    water_area = float((mask == 3).sum()) * gsd * gsd
    water_pct = water_area / parcel_area * 100.0

    assert water_pct > 0.0
    assert abs(water_pct - scene["metrics"]["water_pct"]) < 0.01
    assert scene["metrics"]["water_area_m2"] == pytest.approx(water_area, abs=0.02)


def test_gap_metrics_match_truth_polygons(tmp_path: Path) -> None:
    result = generate_scene("tiny", 1, tmp_path / "scene", overwrite=True)
    scene = json.loads(result.files["scene"].read_text(encoding="utf-8"))
    gaps = json.loads(result.files["truth_gaps"].read_text(encoding="utf-8"))

    gap_area = sum(float(feature["properties"]["area_m2"]) for feature in gaps["features"])
    assert gaps["features"]
    assert gap_area > 0
    assert abs(gap_area - scene["metrics"]["gap_area_m2"]) / gap_area < 0.01
    assert len(gaps["features"]) == scene["gap_count"]
