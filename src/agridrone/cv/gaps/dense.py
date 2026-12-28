"""Dense-crop gap detector using a square grid of vegetation cover."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import numpy as np
from affine import Affine
from rasterio.crs import CRS
from rasterio.features import rasterize
from shapely.geometry import mapping
from shapely.geometry.base import BaseGeometry

from agridrone.cv.gaps.common import GapDetection, build_gap_detections, make_class_mask
from agridrone.cv.gaps.vegetation import detect_vegetation
from agridrone.geo.grid import make_grid

DEFAULT_DENSE_PARAMS: dict[str, Any] = {
    "inner_buffer_m": 0.0,
    "cell_m": 2.0,
    "abs_cover_threshold": 0.35,
    "rel_cover_threshold": 0.50,
    "min_area_m2": 1.0,
    "write_debug": True,
    "vegetation": {},
}


def detect_gaps_dense(
    rgb: np.ndarray,
    valid_mask: np.ndarray,
    transform: Affine,
    crs: CRS | None,
    parcel_geom_utm: BaseGeometry,
    *,
    pixel_size_m: float | None = None,
    params: Mapping[str, Any] | None = None,
) -> GapDetection:
    """Grid the parcel, compute vegetation cover per cell and mark low-cover cells."""
    cfg = dict(DEFAULT_DENSE_PARAMS)
    if params:
        cfg.update(params)
    if pixel_size_m is None:
        pixel_size_m = float(abs(transform.a))
    vegetation_detection = detect_vegetation(rgb, valid_mask, cfg.get("vegetation") or {})
    vegetation = vegetation_detection.vegetation
    weed = vegetation_detection.weed
    valid = np.asarray(valid_mask, dtype=bool)
    grid = make_grid(
        parcel_geom_utm,
        float(cfg["cell_m"]),
        crs=crs.to_string() if crs is not None else "EPSG:32635",
    )
    if len(grid) == 0:
        empty = np.zeros(valid.shape, dtype=bool)
        classes = make_class_mask(valid, vegetation, weed, empty)
        return GapDetection(
            classes, vegetation, weed, empty, build_gap_detections(empty, weed, transform, crs)
        )
    shapes = [(mapping(geometry), index + 1) for index, geometry in enumerate(grid.geometry)]
    cell_ids = rasterize(
        shapes,
        out_shape=valid.shape,
        transform=transform,
        fill=0,
        dtype="int32",
    )
    cell_count = len(grid)
    valid_ids = cell_ids[valid]
    total = np.bincount(valid_ids, minlength=cell_count + 1)[1:]
    vegetated = np.bincount(cell_ids[valid & vegetation], minlength=cell_count + 1)[1:]
    cover = np.divide(
        vegetated.astype(np.float32),
        np.maximum(total.astype(np.float32), 1.0),
        out=np.ones(cell_count, dtype=np.float32),
        where=total > 0,
    )
    covered = total > 0
    median_cover = float(np.median(cover[covered])) if covered.any() else 0.0
    gap_cells = covered & (
        (cover < float(cfg["abs_cover_threshold"]))
        | (cover < float(cfg["rel_cover_threshold"]) * median_cover)
    )
    gap_polygons = [
        geometry for geometry, is_gap in zip(grid.geometry, gap_cells, strict=True) if bool(is_gap)
    ]
    if gap_polygons:
        gap_mask = (
            rasterize(
                [(mapping(polygon), 1) for polygon in gap_polygons],
                out_shape=valid.shape,
                transform=transform,
                fill=0,
                dtype="uint8",
            ).astype(bool)
            & valid
        )
    else:
        gap_mask = np.zeros(valid.shape, dtype=bool)
    min_pixels = max(1, round(float(cfg["min_area_m2"]) / max(pixel_size_m * pixel_size_m, 1e-9)))
    from agridrone.cv.water.baseline import _remove_small_components

    gap_mask = _remove_small_components(gap_mask, min_pixels)
    classes = make_class_mask(valid, vegetation, weed, gap_mask)
    detections = build_gap_detections(gap_mask, weed, transform, crs)
    debug: dict[str, np.ndarray] = {
        "vegetation": vegetation,
        "gap": gap_mask,
        "weed": weed,
    }
    return GapDetection(
        classes=classes,
        vegetation=vegetation,
        weed=weed,
        gap_mask=gap_mask,
        detections=detections,
        debug_masks=debug,
        extra_stats={
            "veg_cover_pct": float(vegetation.sum() / max(int(valid.sum()), 1) * 100.0),
            "median_cell_cover": median_cover,
        },
    )
