"""Raster alignment, tiled reading and reference-preserving writes."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import rasterio
from affine import Affine
from rasterio.crs import CRS
from rasterio.enums import Resampling
from rasterio.warp import reproject
from rasterio.windows import Window

from agridrone.geo.cog import CogKind, to_cog


@dataclass(frozen=True, slots=True)
class AlignedRaster:
    """A raster array aligned to the reference grid."""

    path: Path
    data: np.ndarray
    mask: np.ndarray
    transform: Affine
    crs: CRS
    nodata: float | None
    count: int
    dtype: str


@dataclass(frozen=True, slots=True)
class WindowTile:
    """One overlapping raster window with its local transform."""

    path: Path
    row: int
    col: int
    window: Window
    transform: Affine
    data: np.ndarray


def open_aligned(
    paths: Sequence[Path],
    *,
    resampling: Resampling = Resampling.bilinear,
) -> list[AlignedRaster]:
    """Read rasters onto the grid (CRS, resolution, extent) of the first path.

    Data is resampled to the reference grid; nodata is preserved. Use
    ``Resampling.nearest`` for classification masks.
    """
    if not paths:
        raise ValueError("At least one raster path is required")
    ref_path = Path(paths[0])
    with rasterio.open(ref_path) as reference:
        if reference.crs is None:
            raise ValueError(f"Reference raster has no CRS: {ref_path}")
        ref_crs = reference.crs
        ref_transform = reference.transform
        ref_height = reference.height
        ref_width = reference.width

    results: list[AlignedRaster] = []
    for raw_path in paths:
        path = Path(raw_path)
        with rasterio.open(path) as source:
            if source.crs is None:
                raise ValueError(f"Raster has no CRS: {path}")
            same_grid = (
                source.crs == ref_crs
                and source.transform == ref_transform
                and source.height == ref_height
                and source.width == ref_width
            )
            if same_grid:
                data = source.read()
                masks = source.read_masks()
                mask = (
                    np.all(masks > 0, axis=0)
                    if source.count > 0
                    else np.ones((ref_height, ref_width), dtype=bool)
                )
            else:
                dtype = source.dtypes[0]
                fill = source.nodata if source.nodata is not None else 0
                data = np.full((source.count, ref_height, ref_width), fill, dtype=dtype)
                for band in range(1, source.count + 1):
                    reproject(
                        source=rasterio.band(source, band),
                        destination=data[band - 1],
                        src_transform=source.transform,
                        src_crs=source.crs,
                        src_nodata=source.nodata,
                        dst_transform=ref_transform,
                        dst_crs=ref_crs,
                        dst_nodata=source.nodata,
                        resampling=resampling,
                    )
                source_mask = np.all(source.read_masks() > 0, axis=0).astype("uint8")
                destination_mask = np.zeros((ref_height, ref_width), dtype="uint8")
                reproject(
                    source=source_mask,
                    destination=destination_mask,
                    src_transform=source.transform,
                    src_crs=source.crs,
                    src_nodata=0,
                    dst_transform=ref_transform,
                    dst_crs=ref_crs,
                    dst_nodata=0,
                    resampling=Resampling.nearest,
                )
                mask = destination_mask.astype(bool)
            results.append(
                AlignedRaster(
                    path=path,
                    data=data,
                    mask=mask,
                    transform=ref_transform,
                    crs=ref_crs,
                    nodata=source.nodata,
                    count=source.count,
                    dtype=source.dtypes[0],
                )
            )
    return results


def read_window_tiles(
    path: Path,
    tile: int = 512,
    overlap: int = 64,
) -> Iterator[WindowTile]:
    """Yield overlapping image windows, each with its own transformed window."""
    if tile <= 0:
        raise ValueError("tile must be positive")
    if overlap < 0 or overlap >= tile:
        raise ValueError("overlap must be in [0, tile)")
    path = Path(path)
    stride = tile - overlap
    with rasterio.open(path) as dataset:
        for row in range(0, dataset.height, stride):
            for col in range(0, dataset.width, stride):
                width = min(tile, dataset.width - col)
                height = min(tile, dataset.height - row)
                if width <= 0 or height <= 0:
                    continue
                window = Window(col_off=col, row_off=row, width=width, height=height)
                yield WindowTile(
                    path=path,
                    row=row,
                    col=col,
                    window=window,
                    transform=dataset.window_transform(window),
                    data=dataset.read(window=window),
                )


def write_like(
    reference: Path,
    array: np.ndarray,
    destination: Path,
    *,
    nodata: float | int | None = None,
    dtype: str | None = None,
    compress: str = "DEFLATE",
) -> Path:
    """Write an array using the reference raster's CRS, transform and grid."""
    reference = Path(reference)
    destination = Path(destination)
    data = array if array.ndim == 3 else array[np.newaxis, ...]
    with rasterio.open(reference) as ref:
        if data.shape[1] != ref.height or data.shape[2] != ref.width:
            raise ValueError(
                f"Array shape {data.shape} does not match reference grid "
                f"({ref.count}, {ref.height}, {ref.width})"
            )
        profile = ref.profile.copy()
        block_size = 16 if min(ref.width, ref.height) < 256 else 256
        profile.update(
            driver="GTiff",
            count=data.shape[0],
            height=data.shape[1],
            width=data.shape[2],
            dtype=dtype or str(data.dtype),
            crs=ref.crs,
            transform=ref.transform,
            compress=compress,
            tiled=True,
            blockxsize=block_size,
            blockysize=block_size,
        )
        if nodata is not None:
            profile["nodata"] = nodata
        elif ref.nodata is not None:
            profile["nodata"] = ref.nodata
        destination.parent.mkdir(parents=True, exist_ok=True)
        with rasterio.open(destination, "w", **profile) as dst:
            dst.write(data.astype(profile["dtype"], copy=False))
    return destination


def write_cog_like(
    reference: Path,
    array: np.ndarray,
    destination: Path,
    kind: CogKind = "rgb",
    *,
    nodata: float | int | None = None,
    dtype: str | None = None,
) -> Path:
    """Write an array on the reference grid and encode it as a COG."""
    temporary = destination.with_name(f"{destination.name}.tmp.tif")
    write_like(reference, array, temporary, nodata=nodata, dtype=dtype)
    try:
        to_cog(temporary, destination, kind=kind)
    finally:
        temporary.unlink(missing_ok=True)
    return destination
