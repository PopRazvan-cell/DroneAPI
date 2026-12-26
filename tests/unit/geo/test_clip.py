"""Tests for clipping a raster to a parcel (transform and valid mask)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import box

from agridrone.geo.clip import clip_to_parcel

WEST = 500_000.0
NORTH = 5_000_000.0


def _raster(path: Path) -> Path:
    array = np.full((100, 100), 7.0, dtype=np.float32)
    array[50, 50] = -9999.0
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=100,
        height=100,
        count=1,
        dtype="float32",
        crs="EPSG:32635",
        transform=from_origin(WEST, NORTH, 1.0, 1.0),
        nodata=-9999.0,
    ) as dataset:
        dataset.write(array, 1)
    return path


def test_clip_to_parcel_updates_transform_and_mask(tmp_path: Path) -> None:
    raster = _raster(tmp_path / "raster.tif")
    parcel = box(WEST + 20.0, NORTH - 60.0, WEST + 60.0, NORTH - 20.0)
    clipped = clip_to_parcel(raster, parcel)
    assert clipped.data.shape == (1, 40, 40)
    assert clipped.transform.c == WEST + 20.0
    assert clipped.transform.f == NORTH - 20.0
    assert clipped.transform.a == 1.0 and clipped.transform.e == -1.0
    assert clipped.valid_mask.sum() == 40 * 40 - 1
    assert not clipped.valid_mask[30, 30]
    assert clipped.bounds == (WEST + 20.0, NORTH - 60.0, WEST + 60.0, NORTH - 20.0)


def test_clip_inner_buffer_reduces_window_and_mask(tmp_path: Path) -> None:
    raster = _raster(tmp_path / "raster.tif")
    parcel = box(WEST + 20.0, NORTH - 60.0, WEST + 60.0, NORTH - 20.0)
    clipped = clip_to_parcel(raster, parcel, inner_buffer_m=5.0)
    assert clipped.valid_mask.shape == (30, 30)
    assert clipped.valid_mask.sum() == 30 * 30 - 1
    assert clipped.transform.c == WEST + 25.0
    assert clipped.transform.f == NORTH - 25.0
