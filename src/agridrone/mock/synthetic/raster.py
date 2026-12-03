"""GeoTIFF/COG and preview helpers for synthetic scenes."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import rasterio
from PIL import Image
from rasterio.enums import ColorInterp, Resampling
from rasterio.transform import Affine


def write_cog(
    path: Path,
    array: np.ndarray,
    transform: Affine,
    crs: str,
    *,
    nodata: float | int | None = None,
    overview_resampling: Resampling = Resampling.nearest,
) -> None:
    """Write a Cloud Optimized GeoTIFF with internal overviews."""
    data = array if array.ndim == 3 else array[np.newaxis, ...]
    count, height, width = data.shape
    dtype = str(data.dtype)
    predictor = 3 if np.issubdtype(data.dtype, np.floating) else 2
    profile: dict[str, object] = {
        "driver": "COG",
        "height": height,
        "width": width,
        "count": count,
        "dtype": dtype,
        "crs": crs,
        "transform": transform,
        "blocksize": 512,
        "compress": "DEFLATE",
        "predictor": predictor,
        "level": 1,
        "num_threads": "ALL_CPUS",
        "overview_count": 4,
        "overview_resampling": overview_resampling.name.upper(),
        "BIGTIFF": "IF_SAFER",
    }
    if nodata is not None:
        profile["nodata"] = nodata
    if count == 3 and data.dtype == np.uint8:
        profile["interleave"] = "pixel"

    with rasterio.open(path, "w", **profile) as dataset:
        if count == 3 and data.dtype == np.uint8:
            dataset.colorinterp = (ColorInterp.red, ColorInterp.green, ColorInterp.blue)
        dataset.write(data)


def write_preview(rgb: np.ndarray, path: Path, max_size: int = 2048) -> None:
    image = Image.fromarray(rgb, mode="RGB")
    image.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
    image.save(path, format="JPEG", quality=88)
