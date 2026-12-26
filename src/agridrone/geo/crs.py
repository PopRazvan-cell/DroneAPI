"""CRS helpers for metric calculations (contracts §3)."""

from __future__ import annotations

from typing import Any

import numpy as np
import shapely
from pyproj import CRS, Transformer
from shapely.geometry.base import BaseGeometry

WGS84 = CRS.from_epsg(4326)
UTM_EAST_ROMANIA = 32635
UTM_WEST_ROMANIA = 32634
ROMANIA_BBOX = (20.0, 43.5, 30.0, 48.5)
_UTM_ZONE_BOUNDARY_LON = 24.0


def utm_epsg_for(geometry: BaseGeometry) -> int:
    """Choose UTM 35N for eastern Romania and UTM 34N for western Romania."""
    return UTM_EAST_ROMANIA if geometry.centroid.x >= _UTM_ZONE_BOUNDARY_LON else UTM_WEST_ROMANIA


def utm_crs_for(geometry: BaseGeometry) -> CRS:
    """Return the pyproj CRS for the Romanian UTM zone of a WGS84 geometry."""
    return CRS.from_epsg(utm_epsg_for(geometry))


def _transform_coords(coords: np.ndarray, transformer: Transformer) -> np.ndarray:
    x, y = transformer.transform(coords[:, 0], coords[:, 1])
    return np.column_stack((x, y))


def transform_geometry(geometry: BaseGeometry, src_crs: Any, dst_crs: Any) -> BaseGeometry:
    """Transform a shapely geometry between two CRSs using always_xy."""
    transformer = Transformer.from_crs(src_crs, dst_crs, always_xy=True)
    return shapely.transform(geometry, lambda coords: _transform_coords(coords, transformer))


def to_utm(geometry: BaseGeometry) -> BaseGeometry:
    """Transform a WGS84 geometry to the Romanian UTM zone for its centroid."""
    return transform_geometry(geometry, WGS84, utm_crs_for(geometry))


def to_4326(geometry: BaseGeometry, crs: Any) -> BaseGeometry:
    """Transform a geometry from a projected CRS back to WGS84 lon/lat."""
    return transform_geometry(geometry, crs, WGS84)


def area_m2(geometry: BaseGeometry) -> float:
    """Area in square metres of a WGS84 geometry, measured in UTM."""
    return float(to_utm(geometry).area)


def area_ha(geometry: BaseGeometry) -> float:
    return area_m2(geometry) / 10_000.0


def inside_romania(geometry: BaseGeometry) -> bool:
    min_lon, min_lat, max_lon, max_lat = (float(value) for value in geometry.bounds)
    west, south, east, north = ROMANIA_BBOX
    return bool(west <= min_lon <= max_lon <= east and south <= min_lat <= max_lat <= north)
