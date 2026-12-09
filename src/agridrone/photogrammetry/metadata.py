"""Raster metadata helpers for photogrammetry results."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import rasterio
from pyproj import CRS, Transformer
from shapely.geometry import box, mapping


@dataclass(frozen=True, slots=True)
class RasterMetadata:
    crs: str | None
    gsd_cm: float | None
    footprint: dict[str, Any] | None
    bounds: dict[str, float] | None


def read_raster_metadata(path: Path) -> RasterMetadata:
    try:
        with rasterio.open(path) as dataset:
            crs = dataset.crs
            crs_text = crs.to_string() if crs else None
            gsd_cm = (
                abs(dataset.transform.a) * 100.0 if crs and CRS.from_user_input(crs).is_projected else None
            )
            bounds = {
                "min_lon": float(dataset.bounds.left),
                "min_lat": float(dataset.bounds.bottom),
                "max_lon": float(dataset.bounds.right),
                "max_lat": float(dataset.bounds.top),
            }
            footprint = None
            if crs:
                transformer = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
                x0, y0, x1, y1 = dataset.bounds
                corners = [transformer.transform(x, y) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
                lon = [point[0] for point in corners]
                lat = [point[1] for point in corners]
                footprint = mapping(box(min(lon), min(lat), max(lon), max(lat)))
                bounds = {
                    "min_lon": min(lon),
                    "min_lat": min(lat),
                    "max_lon": max(lon),
                    "max_lat": max(lat),
                }
            return RasterMetadata(crs=crs_text, gsd_cm=gsd_cm, footprint=footprint, bounds=bounds)
    except Exception as exc:
        raise ValueError(f"Cannot read raster metadata from {path}: {exc}") from exc
