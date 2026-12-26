"""Terrain analysis tests on synthetic arrays and the generated water scene."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import rasterio

from agridrone.geo.terrain import (
    depth_in_sink,
    fill_depressions,
    flow_accumulation,
    slope,
    twi,
)
from agridrone.mock.synthetic.scene import SceneResult


def _bowl(size: int = 41) -> np.ndarray:
    yy, xx = np.mgrid[0:size, 0:size]
    cx = cy = size // 2
    return (0.05 * ((xx - cx) ** 2 + (yy - cy) ** 2)).astype(np.float32)


def test_fill_depressions_raises_bowl_floor() -> None:
    dsm = _bowl()
    filled = fill_depressions(dsm)
    center = dsm.shape[0] // 2
    assert filled[center, center] > dsm[center, center]
    assert filled[center, center] > dsm[center + 3, center]
    assert filled.dtype == np.float32


def test_depth_in_sink_and_derivatives_on_bowl() -> None:
    dsm = _bowl()
    depth = depth_in_sink(dsm)
    center = (dsm.shape[0] // 2, dsm.shape[1] // 2)
    assert depth[center] > 0
    assert depth[0, 0] == 0
    slope_deg = slope(dsm)
    assert slope_deg.shape == dsm.shape
    assert np.isfinite(slope_deg).all()
    accumulation = flow_accumulation(dsm)
    assert accumulation[center] > accumulation[0, 0]
    wetness = twi(dsm)
    assert wetness.shape == dsm.shape
    assert np.isfinite(wetness).all()


def test_depth_in_sink_finds_water_scene_depressions(water_scene: SceneResult) -> None:
    depth = depth_in_sink(water_scene.files["dsm"], use_whitebox=True)
    assert depth.max() > 0.01
    assert int((depth > 0.005).sum()) > 0


def test_whitebox_path_matches_shape(tmp_path: Path) -> None:
    dsm = _bowl(64).astype(np.float32)
    path = tmp_path / "dsm.tif"
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=64,
        height=64,
        count=1,
        dtype="float32",
        crs="EPSG:32635",
        transform=rasterio.transform.from_origin(500_000, 5_000_000, 1.0, 1.0),
        nodata=-9999.0,
    ) as dataset:
        dataset.write(dsm, 1)
    filled = fill_depressions(path, use_whitebox=True)
    assert filled.shape == (64, 64)
    assert np.isfinite(filled).all()
    assert slope(path, use_whitebox=True).shape == (64, 64)
    assert flow_accumulation(path, use_whitebox=True).shape == (64, 64)
