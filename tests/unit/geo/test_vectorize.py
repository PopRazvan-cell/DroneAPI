"""Vectorization tests on synthetic masks and the generated water scene."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin

from agridrone.geo.vectorize import mask_to_polygons
from agridrone.mock.synthetic.scene import SceneResult


def test_mask_to_polygons_areas_and_classes(tmp_path: Path) -> None:
    mask = np.zeros((10, 10), dtype=np.uint8)
    mask[1:4, 2:6] = 3
    mask[6:9, 7:9] = 1
    mask[0, 0] = 3
    transform = from_origin(500_000, 5_000_000, 2.0, 2.0)

    gdf = mask_to_polygons(
        mask,
        transform,
        {1: "soil", 3: "water"},
        min_area_m2=10.0,
    )
    assert set(gdf["class_name"]) == {"water", "soil"}
    assert set(gdf["class_code"]) == {1, 3}
    water = gdf[gdf["class_name"] == "water"]
    # 3x4 rectangle (12 pixels * 4 m²) plus isolated 1-pixel polygon filtered out.
    assert water["area_m2"].sum() == 48.0
    assert len(water) == 1
    soil = gdf[gdf["class_name"] == "soil"]
    assert soil["area_m2"].sum() == 24.0
    assert gdf.crs is not None and gdf.crs.to_epsg() == 32635


def test_vectorize_truth_mask_matches_water_area(water_scene: SceneResult) -> None:
    truth = water_scene.files["truth_mask"]
    with rasterio.open(truth) as dataset:
        mask = dataset.read(1)
        transform = dataset.transform
        crs = dataset.crs
    scene_json = json.loads(water_scene.files["scene"].read_text(encoding="utf-8"))
    expected = float(scene_json["metrics"]["water_area_m2"])
    polygons = mask_to_polygons(
        mask,
        transform,
        {3: "water"},
        min_area_m2=0.0,
        crs=crs.to_string() if crs else "EPSG:32635",
    )
    actual = float(polygons["area_m2"].sum())
    assert abs(actual - expected) / expected < 0.01
