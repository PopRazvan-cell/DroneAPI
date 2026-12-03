"""Parcel geometry validation and conversion (EPSG:4326 / UTM)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import shapely
from shapely.geometry import GeometryCollection, MultiPolygon, Point, Polygon, mapping, shape
from shapely.geometry.base import BaseGeometry

from agridrone.core.errors import InvalidInputError
from agridrone.geo.crs import area_ha as polygon_area_ha
from agridrone.geo.crs import inside_romania

MAX_PARCEL_AREA_HA = 2000.0


@dataclass(frozen=True, slots=True)
class ParcelGeometry:
    geometry: MultiPolygon
    bbox: tuple[float, float, float, float]
    area_ha: float


def _polygon_parts(geometry: BaseGeometry) -> list[Polygon]:
    if isinstance(geometry, Polygon):
        return [geometry]
    if isinstance(geometry, MultiPolygon):
        return list(geometry.geoms)
    if isinstance(geometry, GeometryCollection):
        parts: list[Polygon] = []
        for part in geometry.geoms:
            parts.extend(_polygon_parts(part))
        return parts
    return []


def _as_multipolygon(geometry: BaseGeometry) -> MultiPolygon:
    parts = _polygon_parts(geometry)
    if not parts:
        raise InvalidInputError("Geometry must be a Polygon or MultiPolygon")
    return MultiPolygon(parts) if len(parts) > 1 else MultiPolygon([parts[0]])


def normalize_parcel_geometry(geojson: dict[str, Any]) -> ParcelGeometry:
    """Repair, validate and normalize an imported parcel polygon."""
    try:
        geometry = shape(geojson)
    except Exception as exc:
        raise InvalidInputError(f"Invalid GeoJSON geometry: {exc}") from exc
    if not isinstance(geometry, (Polygon, MultiPolygon, GeometryCollection)):
        raise InvalidInputError("Geometry must be a Polygon or MultiPolygon")
    if not geometry.is_valid:
        geometry = shapely.make_valid(geometry)
    polygon = _as_multipolygon(geometry)
    if polygon.is_empty:
        raise InvalidInputError("Geometry is empty")
    if not inside_romania(polygon):
        raise InvalidInputError("Parcel geometry is outside Romania")
    hectares = polygon_area_ha(polygon)
    if hectares <= 0:
        raise InvalidInputError("Parcel area must be positive")
    if hectares > MAX_PARCEL_AREA_HA:
        raise InvalidInputError(
            f"Parcel area {hectares:.1f} ha exceeds the {MAX_PARCEL_AREA_HA:.0f} ha limit"
        )
    return ParcelGeometry(
        geometry=polygon,
        bbox=tuple(float(value) for value in polygon.bounds),  # type: ignore[arg-type]
        area_ha=hectares,
    )


def valid_point(geojson: dict[str, Any]) -> tuple[float, float]:
    try:
        geometry = shape(geojson)
    except Exception as exc:
        raise InvalidInputError(f"Invalid GeoJSON point: {exc}") from exc
    if not isinstance(geometry, Point):
        raise InvalidInputError("Location must be a GeoJSON Point")
    lon, lat = float(geometry.x), float(geometry.y)
    if not -180.0 <= lon <= 180.0 or not -90.0 <= lat <= 90.0:
        raise InvalidInputError("Point coordinates are out of range")
    return lon, lat


def geometry_to_geojson(geometry: BaseGeometry) -> dict[str, Any]:
    return dict(mapping(geometry))


def parse_bbox_query(value: str) -> tuple[float, float, float, float]:
    parts = value.split(",")
    if len(parts) != 4:
        raise InvalidInputError("bbox must be min_lon,min_lat,max_lon,max_lat")
    try:
        min_lon, min_lat, max_lon, max_lat = (float(part) for part in parts)
    except ValueError as exc:
        raise InvalidInputError("bbox values must be numbers") from exc
    if not (-180.0 <= min_lon < max_lon <= 180.0 and -90.0 <= min_lat < max_lat <= 90.0):
        raise InvalidInputError("bbox is invalid")
    return min_lon, min_lat, max_lon, max_lat
