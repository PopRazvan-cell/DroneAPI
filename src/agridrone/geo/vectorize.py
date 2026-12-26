"""Vectorize classification masks into GeoDataFrames."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import geopandas as gpd
import numpy as np
from affine import Affine
from rasterio.features import shapes
from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry


def mask_to_polygons(
    mask: np.ndarray,
    transform: Affine,
    classes: Mapping[int, str],
    min_area_m2: float = 0.0,
    simplify_m: float = 0.0,
    *,
    crs: str = "EPSG:32635",
) -> gpd.GeoDataFrame:
    """Convert a class-code mask into UTM polygons with areas.

    Only codes present in ``classes`` and different from 0 (nodata) are
    emitted. Polygons smaller than ``min_area_m2`` are discarded.
    """
    array = np.asarray(mask, dtype=np.int32)
    if array.ndim != 2:
        raise ValueError("mask must be a 2D array")
    if min_area_m2 < 0 or simplify_m < 0:
        raise ValueError("min_area_m2 and simplify_m must be non-negative")
    records: list[dict[str, Any]] = []
    for code, class_name in classes.items():
        code = int(code)
        if code == 0:
            continue
        binary = array == code
        if not binary.any():
            continue
        for geojson, _value in shapes(
            binary.astype("uint8"),
            mask=binary,
            transform=transform,
            connectivity=4,
        ):
            geometry: BaseGeometry = shape(geojson)
            if simplify_m > 0:
                geometry = geometry.simplify(simplify_m, preserve_topology=True)
            area = float(geometry.area)
            if geometry.is_empty or area < min_area_m2:
                continue
            records.append(
                {
                    "class_name": class_name,
                    "class_code": code,
                    "area_m2": area,
                    "geometry": geometry,
                }
            )
    return gpd.GeoDataFrame(
        records,
        columns=["class_name", "class_code", "area_m2", "geometry"],
        geometry="geometry",
        crs=crs,
    )
