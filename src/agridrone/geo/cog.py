"""Cloud Optimized GeoTIFF conversion with per-kind encoding rules."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import rasterio
from rio_cogeo.cogeo import cog_translate

CogKind = Literal["rgb", "dem", "mask", "prob"]
OverviewResampling = Literal[
    "nearest", "bilinear", "cubic", "cubic_spline", "lanczos", "average", "mode", "gauss", "rms"
]


def to_cog(
    source: Path,
    destination: Path,
    kind: CogKind = "rgb",
    *,
    block_size: int = 512,
) -> Path:
    """Convert a raster to a valid COG with compression/resampling suited to its kind."""
    if kind not in {"rgb", "dem", "mask", "prob"}:
        raise ValueError(f"Unsupported COG kind: {kind}")
    source = Path(source)
    destination = Path(destination)
    if not source.is_file():
        raise FileNotFoundError(f"Raster not found: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)

    with rasterio.open(source) as dataset:
        count = dataset.count
        dtype = dataset.dtypes[0]
        nodata = dataset.nodata

    kwargs: dict[str, object] = {
        "driver": "GTiff",
        "tiled": True,
        "blockxsize": block_size,
        "blockysize": block_size,
        "BIGTIFF": "IF_SAFER",
    }
    overview_resampling: OverviewResampling
    if kind == "rgb":
        if count == 3 and dtype == "uint8":
            kwargs["compress"] = "JPEG"
        else:
            kwargs["compress"] = "DEFLATE"
            kwargs["predictor"] = 2
        overview_resampling = "average"
        output_nodata = nodata
    elif kind == "dem":
        kwargs["compress"] = "DEFLATE"
        kwargs["predictor"] = 3 if dtype.startswith("float") else 2
        overview_resampling = "bilinear"
        output_nodata = nodata
    elif kind == "mask":
        kwargs["compress"] = "DEFLATE"
        kwargs["predictor"] = 2
        overview_resampling = "nearest"
        output_nodata = 0 if nodata is None else nodata
    else:  # prob
        kwargs["compress"] = "DEFLATE"
        kwargs["predictor"] = 2
        overview_resampling = "average"
        output_nodata = nodata

    cog_translate(
        source,
        destination,
        kwargs,
        nodata=output_nodata,
        overview_resampling=overview_resampling,
        quiet=True,
    )
    return destination
