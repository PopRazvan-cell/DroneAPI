"""Clip a raster window to a parcel geometry in a projected CRS."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import rasterio
from affine import Affine
from rasterio.crs import CRS
from rasterio.features import geometry_mask
from rasterio.windows import Window, from_bounds
from rasterio.windows import bounds as window_bounds
from shapely.geometry import mapping
from shapely.geometry.base import BaseGeometry


@dataclass(frozen=True, slots=True)
class ClippedRaster:
    """A parcel-window raster with its window transform and valid mask."""

    data: np.ndarray
    valid_mask: np.ndarray
    transform: Affine
    crs: CRS
    nodata: float | None
    window: Window
    bounds: tuple[float, float, float, float]


def clip_to_parcel(
    raster: Path,
    parcel_geom_utm: BaseGeometry,
    inner_buffer_m: float = 0.0,
) -> ClippedRaster:
    """Clip a raster to the parcel bounding window and return a valid-pixel mask.

    The returned transform is the transform of the clipped window, not the
    original raster transform. Pixels outside the parcel or with nodata are
    false in ``valid_mask``.
    """
    raster = Path(raster)
    geometry = parcel_geom_utm
    if inner_buffer_m < 0:
        raise ValueError("inner_buffer_m must be non-negative")
    if inner_buffer_m > 0:
        geometry = geometry.buffer(-inner_buffer_m)
    if geometry.is_empty:
        raise ValueError("Parcel geometry is empty after inner buffer")
    min_x, min_y, max_x, max_y = geometry.bounds
    with rasterio.open(raster) as source:
        if source.crs is None:
            raise ValueError(f"Raster has no CRS: {raster}")
        raw_window = from_bounds(min_x, min_y, max_x, max_y, transform=source.transform)
        col_start = max(0, int(np.floor(raw_window.col_off)))
        row_start = max(0, int(np.floor(raw_window.row_off)))
        col_end = min(source.width, int(np.ceil(raw_window.col_off + raw_window.width)))
        row_end = min(source.height, int(np.ceil(raw_window.row_off + raw_window.height)))
        if col_end <= col_start or row_end <= row_start:
            raise ValueError("Parcel does not overlap the raster")
        window = Window(col_start, row_start, col_end - col_start, row_end - row_start)
        data = source.read(window=window)
        masks = source.read_masks(window=window)
        transform = source.window_transform(window)
        inside = geometry_mask(
            [mapping(geometry)],
            out_shape=(window.height, window.width),
            transform=transform,
            invert=True,
            all_touched=True,
        )
        valid_mask = inside & np.all(masks > 0, axis=0)
        bounds = window_bounds(window, source.transform)
        return ClippedRaster(
            data=data,
            valid_mask=valid_mask,
            transform=transform,
            crs=source.crs,
            nodata=source.nodata,
            window=window,
            bounds=(float(bounds[0]), float(bounds[1]), float(bounds[2]), float(bounds[3])),
        )
