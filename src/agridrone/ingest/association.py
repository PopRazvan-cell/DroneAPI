"""Pure GPS-to-parcel association."""

from __future__ import annotations

from typing import Any

from shapely.geometry import Point, shape

from agridrone.geo.crs import to_utm, transform_geometry, utm_crs_for


def point_inside_parcel(
    longitude: float,
    latitude: float,
    parcel_geojson: dict[str, Any],
    buffer_m: float = 50.0,
) -> bool:
    """Check a WGS84 point against a parcel polygon with a metric buffer."""
    parcel = shape(parcel_geojson)
    utm_crs = utm_crs_for(parcel)
    parcel_utm = to_utm(parcel)
    point_utm = transform_geometry(Point(longitude, latitude), "EPSG:4326", utm_crs)
    return bool(parcel_utm.buffer(buffer_m).contains(point_utm))
