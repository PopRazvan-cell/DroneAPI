"""Tests for COG conversion per raster kind (step 06)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin
from rio_cogeo.cogeo import cog_validate

from agridrone.geo.cog import to_cog

TRANSFORM = from_origin(500_000, 5_000_000, 1.0, 1.0)


def _write(path: Path, array: np.ndarray, *, nodata: float | int | None = None) -> Path:
    data = array if array.ndim == 3 else array[np.newaxis, ...]
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=data.shape[2],
        height=data.shape[1],
        count=data.shape[0],
        dtype=data.dtype,
        crs="EPSG:32635",
        transform=TRANSFORM,
        nodata=nodata,
    ) as dataset:
        dataset.write(data)
    return path


def test_to_cog_rgb_dem_prob_pass_validation(tmp_path: Path) -> None:
    rgb = np.zeros((3, 1024, 1024), dtype=np.uint8)
    rgb[0] = 200
    rgb[1, 20:70, 20:70] = 150
    rgb[2, ::4, :] = 100
    dem = np.linspace(-2.0, 5.0, 1024 * 1024, dtype=np.float32).reshape(1024, 1024)
    prob = np.linspace(0, 255, 1024 * 1024, dtype=np.uint8).reshape(1024, 1024)

    for kind, array, nodata in (
        ("rgb", rgb, None),
        ("dem", dem, -9999.0),
        ("prob", prob, None),
    ):
        source = _write(tmp_path / f"{kind}.tif", array, nodata=nodata)
        destination = to_cog(source, tmp_path / f"{kind}.cog.tif", kind=kind)
        valid, errors, _ = cog_validate(destination)
        assert valid, f"{kind}: {errors}"
        with rasterio.open(destination) as dataset:
            assert dataset.crs is not None
            assert dataset.crs.to_epsg() == 32635
            assert dataset.overviews(1)


def test_mask_overviews_preserve_class_values(tmp_path: Path) -> None:
    mask = np.zeros((1024, 1024), dtype=np.uint8)
    mask[128:384, 128:384] = 1
    mask[512:768, 512:768] = 3
    mask[768:960, 128:320] = 6
    source = _write(tmp_path / "mask.tif", mask, nodata=0)
    destination = to_cog(source, tmp_path / "mask.cog.tif", kind="mask")
    valid, errors, _ = cog_validate(destination)
    assert valid, errors
    with rasterio.open(destination) as dataset:
        assert dataset.nodata == 0
        assert dataset.overviews(1)
        overview = dataset.read(1, out_shape=(512, 512))
        assert set(np.unique(overview)) <= set(np.unique(mask))
        assert set(np.unique(overview)) == {0, 1, 3, 6}
