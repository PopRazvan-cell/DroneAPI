"""Shared helpers for gap analyzers (step 08)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from affine import Affine
from PIL import Image
from rasterio.crs import CRS
from rio_cogeo.cogeo import cog_validate
from skimage.measure import label

from agridrone.core.classes import ClassCode
from agridrone.geo.cog import to_cog
from agridrone.geo.vectorize import mask_to_polygons


@dataclass(frozen=True, slots=True)
class GapDetection:
    """Intermediate and final outputs of one gap detector run."""

    classes: np.ndarray
    vegetation: np.ndarray
    weed: np.ndarray
    gap_mask: np.ndarray
    detections: gpd.GeoDataFrame
    debug_masks: dict[str, np.ndarray] = field(default_factory=dict)
    extra_stats: dict[str, float] = field(default_factory=dict)


def make_class_mask(
    valid_mask: np.ndarray,
    vegetation: np.ndarray,
    weed: np.ndarray,
    gap_mask: np.ndarray,
) -> np.ndarray:
    """Build a contract §5 class mask with gap as the top overlay."""
    classes = np.zeros(valid_mask.shape, dtype=np.uint8)
    classes[valid_mask] = int(ClassCode.SOIL)
    classes[valid_mask & vegetation] = int(ClassCode.VEGETATION)
    classes[valid_mask & weed] = int(ClassCode.WEED)
    classes[valid_mask & gap_mask] = int(ClassCode.GAP)
    return classes


def build_gap_detections(
    gap_mask: np.ndarray,
    weed_mask: np.ndarray,
    transform: Affine,
    crs: CRS | None,
) -> gpd.GeoDataFrame:
    """Vectorize gap and weed layers into a common detections GeoDataFrame."""
    crs_text = crs.to_string() if crs is not None else "EPSG:32635"
    frames: list[gpd.GeoDataFrame] = []
    for code, name, mask in (
        (int(ClassCode.GAP), "gap", gap_mask),
        (int(ClassCode.WEED), "weed", weed_mask),
    ):
        if not mask.any():
            continue
        layer = mask.astype(np.uint8) * code
        gdf = mask_to_polygons(layer, transform, {code: name}, min_area_m2=0.0, simplify_m=0.05, crs=crs_text)
        if len(gdf):
            gdf["confidence"] = 1.0
            frames.append(gdf)
    if not frames:
        return gpd.GeoDataFrame(
            {
                "class_name": [],
                "class_code": [],
                "area_m2": [],
                "geometry": [],
                "confidence": [],
            },
            geometry="geometry",
            crs=crs_text,
        )
    combined = gpd.GeoDataFrame(
        pd.concat(frames, ignore_index=True),
        geometry="geometry",
        crs=crs_text,
    )
    return combined


def zone_stats(mask: np.ndarray, pixel_area_m2: float) -> tuple[int, float]:
    """Return (number of 8-connected zones, largest zone area in m²)."""
    labels, count = label(mask, connectivity=2, return_num=True)  # type: ignore[no-untyped-call]
    if count == 0:
        return 0, 0.0
    sizes = np.bincount(labels.ravel())[1:]
    return int(count), float(sizes.max() * pixel_area_m2)


def write_mask_cog(
    path: Path,
    mask: np.ndarray,
    transform: Affine,
    crs: CRS | None,
) -> Path:
    """Write a uint8 class mask as a valid COG with nodata=0."""
    temp = path.with_name(f".{path.name}.tmp.tif")
    profile = {
        "driver": "GTiff",
        "height": mask.shape[0],
        "width": mask.shape[1],
        "count": 1,
        "dtype": "uint8",
        "crs": crs,
        "transform": transform,
        "nodata": 0,
        "compress": "DEFLATE",
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(temp, "w", **profile) as dataset:
        dataset.write(mask, 1)
    try:
        to_cog(temp, path, kind="mask")
    finally:
        temp.unlink(missing_ok=True)
    valid, errors, _ = cog_validate(path)
    if not valid:
        raise RuntimeError(f"Generated mask is not a valid COG: {errors}")
    return path


def write_debug_pngs(out_dir: Path, masks: dict[str, np.ndarray]) -> dict[str, Path]:
    """Write debug masks as small PNG files."""
    debug_dir = out_dir / "debug"
    debug_dir.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}
    for name, mask in masks.items():
        destination = debug_dir / f"{name}.png"
        Image.fromarray(mask.astype(np.uint8) * 255).save(destination)
        paths[name] = destination
    return paths
