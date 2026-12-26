"""Tests for raster alignment, tiled windows and reference-preserving writes."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import rasterio
from pyproj import Transformer
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rio_cogeo.cogeo import cog_validate

from agridrone.geo.raster import open_aligned, read_window_tiles, write_cog_like, write_like


def _write(
    path: Path,
    array: np.ndarray,
    *,
    west: float,
    north: float,
    pixel: float,
    crs: str = "EPSG:32635",
    nodata: float | None = None,
) -> Path:
    data = array if array.ndim == 3 else array[np.newaxis, ...]
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=data.shape[2],
        height=data.shape[1],
        count=data.shape[0],
        dtype=data.dtype,
        crs=crs,
        transform=from_origin(west, north, pixel, pixel),
        nodata=nodata,
    ) as dataset:
        dataset.write(data)
    return path


def test_open_aligned_puts_rasters_on_reference_grid(tmp_path: Path) -> None:
    reference = _write(
        tmp_path / "ref.tif",
        np.arange(100, dtype=np.float32).reshape(10, 10),
        west=500_000,
        north=5_000_000,
        pixel=1.0,
        nodata=-9999.0,
    )
    coarse = _write(
        tmp_path / "coarse.tif",
        np.full((5, 5), 7.0, dtype=np.float32),
        west=500_000,
        north=5_000_000,
        pixel=2.0,
        nodata=-9999.0,
    )
    aligned = open_aligned([reference, coarse], resampling=Resampling.nearest)
    assert aligned[0].data.shape == (1, 10, 10)
    assert aligned[1].data.shape == (1, 10, 10)
    assert aligned[1].transform == aligned[0].transform
    assert aligned[1].crs == aligned[0].crs
    assert np.nanmean(aligned[1].data) == pytest.approx(7.0)
    assert aligned[1].mask.shape == (10, 10)


def test_open_aligned_reprojects_wgs84_source_to_utm_reference(tmp_path: Path) -> None:
    reference = _write(
        tmp_path / "ref.tif",
        np.zeros((10, 10), dtype=np.float32),
        west=500_000,
        north=5_000_000,
        pixel=1.0,
    )
    to_wgs = Transformer.from_crs(32635, 4326, always_xy=True)
    corners = [to_wgs.transform(x, y) for x in (500_000, 500_010) for y in (4_999_990, 5_000_000)]
    min_lon = min(c[0] for c in corners)
    max_lon = max(c[0] for c in corners)
    min_lat = min(c[1] for c in corners)
    max_lat = max(c[1] for c in corners)
    source = tmp_path / "wgs.tif"
    with rasterio.open(
        source,
        "w",
        driver="GTiff",
        width=10,
        height=10,
        count=1,
        dtype="float32",
        crs="EPSG:4326",
        transform=from_origin(min_lon, max_lat, (max_lon - min_lon) / 10, (max_lat - min_lat) / 10),
    ) as dataset:
        dataset.write(np.full((1, 10, 10), 3.0, dtype=np.float32))

    aligned = open_aligned([reference, source], resampling=Resampling.nearest)
    assert aligned[1].crs.to_epsg() == 32635
    assert aligned[1].data.shape == (1, 10, 10)
    assert np.nanmean(aligned[1].data) == pytest.approx(3.0, abs=0.5)


def test_read_window_tiles_overlaps_and_uses_window_transform(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "tiles.tif",
        np.arange(100 * 80, dtype=np.int32).reshape(100, 80),
        west=500_000,
        north=5_000_000,
        pixel=1.0,
    )
    tiles = list(read_window_tiles(path, tile=64, overlap=8))
    assert len(tiles) == 4
    first = tiles[0]
    assert first.data.shape == (1, 64, 64)
    assert first.window.col_off == 0 and first.window.row_off == 0
    with rasterio.open(path) as dataset:
        assert first.transform == dataset.window_transform(first.window)
    assert any(tile.row > 0 for tile in tiles)
    assert any(tile.col > 0 for tile in tiles)


def test_write_like_and_write_cog_like_preserve_georeference(tmp_path: Path) -> None:
    reference = _write(
        tmp_path / "ref.tif",
        np.zeros((8, 8), dtype=np.uint8),
        west=500_000,
        north=5_000_000,
        pixel=2.0,
    )
    array = np.arange(64, dtype=np.float32).reshape(8, 8)
    written = write_like(reference, array, tmp_path / "written.tif", nodata=-9999.0)
    with rasterio.open(written) as dataset:
        assert dataset.crs is not None and dataset.crs.to_epsg() == 32635
        assert dataset.transform == from_origin(500_000, 5_000_000, 2.0, 2.0)
        assert dataset.nodata == -9999.0
        assert np.array_equal(dataset.read(1), array)

    cog = write_cog_like(reference, np.full((8, 8), 5, dtype=np.uint8), tmp_path / "out.cog.tif", "mask")
    assert cog_validate(cog)[0]
