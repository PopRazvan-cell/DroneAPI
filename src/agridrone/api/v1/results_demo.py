"""Deterministic demo result data for the H4 endpoints.

The real analyses are produced by the pipeline (steps 10–11). Until that lands, the
results API derives stable synthetic orthomosaics, analyses, detections, weather and
compare results from the persisted parcels and flights so the web app can be built
and exercised against the real API.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from pyproj import CRS
from shapely.geometry import Polygon, box, mapping, shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from agridrone.geo.crs import transform_geometry, utm_crs_for

_DEMO_NAMESPACE = "https://agridrone.dev/demo/"
_WGS84 = CRS.from_epsg(4326)


def demo_orthomosaic_id(flight_id: UUID) -> UUID:
    return uuid5(NAMESPACE_URL, f"{_DEMO_NAMESPACE}orthomosaic/{flight_id}")


def demo_analysis_id(flight_id: UUID) -> UUID:
    return uuid5(NAMESPACE_URL, f"{_DEMO_NAMESPACE}analysis/{flight_id}")


def demo_risk_map_id(parcel_id: UUID) -> UUID:
    return uuid5(NAMESPACE_URL, f"{_DEMO_NAMESPACE}risk-map/{parcel_id}")


@dataclass(frozen=True, slots=True)
class DemoProfile:
    """Synthetic analysis profile used when no persisted analysis exists."""

    key: str
    water_pct: float
    water_zones: int
    gap_pct: float
    gap_zones: int
    veg_cover_pct: float
    weed_pct: float
    wet_soil_pct: float


_DRY = DemoProfile(
    key="reference_dry",
    water_pct=4.2,
    water_zones=2,
    gap_pct=2.6,
    gap_zones=2,
    veg_cover_pct=66.4,
    weed_pct=2.8,
    wet_soil_pct=1.7,
)
_WET = DemoProfile(
    key="post_rain_wet",
    water_pct=10.5,
    water_zones=7,
    gap_pct=0.8,
    gap_zones=1,
    veg_cover_pct=61.2,
    weed_pct=1.9,
    wet_soil_pct=4.2,
)
_RECEDING = DemoProfile(
    key="post_rain_receding",
    water_pct=8.4,
    water_zones=5,
    gap_pct=1.2,
    gap_zones=1,
    veg_cover_pct=72.3,
    weed_pct=1.5,
    wet_soil_pct=3.4,
)
_ROUTINE = DemoProfile(
    key="routine",
    water_pct=6.3,
    water_zones=4,
    gap_pct=1.8,
    gap_zones=2,
    veg_cover_pct=69.0,
    weed_pct=2.1,
    wet_soil_pct=2.6,
)


def demo_profile(flight_type: str, post_rain_ordinal: int = 0) -> DemoProfile:
    """Return the deterministic profile for a flight type and its post-rain order."""
    if flight_type == "reference_dry":
        return _DRY
    if flight_type == "post_rain":
        if post_rain_ordinal <= 0:
            return _WET
        if post_rain_ordinal == 1:
            return _RECEDING
        decay = max(0.55, 1.0 - 0.08 * (post_rain_ordinal - 1))
        return replace(
            _RECEDING,
            key=f"post_rain_receding_{post_rain_ordinal}",
            water_pct=round(_RECEDING.water_pct * decay, 2),
            water_zones=max(1, _RECEDING.water_zones - (post_rain_ordinal - 1)),
            gap_pct=round(_RECEDING.gap_pct * (1.0 + 0.05 * (post_rain_ordinal - 1)), 2),
            weed_pct=round(_RECEDING.weed_pct * decay, 2),
        )
    return _ROUTINE


def demo_analysis_metrics(profile: DemoProfile, parcel_area_ha: float) -> dict[str, Any]:
    """Build KPI values consistent with the parcel area."""
    area_m2 = max(parcel_area_ha, 0.0001) * 10_000.0
    return {
        "water_pct": profile.water_pct,
        "water_area_m2": round(area_m2 * profile.water_pct / 100.0, 1),
        "water_zones": profile.water_zones,
        "gap_pct": profile.gap_pct,
        "veg_cover_pct": profile.veg_cover_pct,
        "weed_pct": profile.weed_pct,
        "wet_soil_pct": profile.wet_soil_pct,
    }


# Normalised slot definitions relative to the parcel's UTM bounding box:
# (center_x, center_y, width_fraction, height_fraction).
_WATER_SLOTS: tuple[tuple[float, float, float, float], ...] = (
    (0.28, 0.32, 0.20, 0.16),
    (0.62, 0.38, 0.18, 0.14),
    (0.44, 0.66, 0.22, 0.12),
    (0.76, 0.68, 0.14, 0.12),
    (0.20, 0.68, 0.14, 0.11),
    (0.54, 0.18, 0.16, 0.10),
    (0.80, 0.24, 0.11, 0.09),
)
_WET_SOIL_SLOTS: tuple[tuple[float, float, float, float], ...] = ((0.36, 0.52, 0.24, 0.16),)
_GAP_SLOTS: tuple[tuple[float, float, float, float], ...] = (
    (0.70, 0.20, 0.20, 0.13),
    (0.23, 0.47, 0.16, 0.11),
)
_WEED_SLOTS: tuple[tuple[float, float, float, float], ...] = ((0.57, 0.82, 0.18, 0.10),)


def _water_slot_indexes(profile: DemoProfile) -> tuple[int, ...]:
    if profile.key == "reference_dry":
        return (0, 1)
    if profile.key == "post_rain_wet":
        return tuple(range(len(_WATER_SLOTS)))
    if profile.key == "post_rain_receding":
        return (0, 2, 4, 5, 6)
    count = max(1, min(profile.water_zones, len(_WATER_SLOTS)))
    return tuple(range(count))


def _round_coords(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, 8)
    if isinstance(value, (list, tuple)):
        return [_round_coords(item) for item in value]
    if isinstance(value, dict):
        return {key: _round_coords(item) for key, item in value.items()}
    return value


def _geometry_payload(geometry: BaseGeometry) -> dict[str, Any]:
    return _round_coords(mapping(geometry))


def _slot_polygons(
    parcel_utm: BaseGeometry,
    utm_crs: CRS,
    slots: Sequence[tuple[float, float, float, float]],
    indexes: Sequence[int],
    target_area_m2: float,
) -> list[tuple[Polygon, float]]:
    """Return clipped UTM polygons whose total area approximates ``target_area_m2``."""
    if target_area_m2 <= 0 or not indexes:
        return []

    minx, miny, maxx, maxy = parcel_utm.bounds
    width = maxx - minx
    height = maxy - miny
    if width <= 0 or height <= 0:
        return []

    chosen = [slots[index] for index in indexes if 0 <= index < len(slots)]
    if not chosen:
        return []

    base_area = width * height * sum(slot[2] * slot[3] for slot in chosen)
    scale = math.sqrt(target_area_m2 / base_area) if base_area > 0 else 1.0
    scale = min(scale, 1.8)

    polygons: list[tuple[Polygon, float]] = []
    for cx, cy, w, h in chosen:
        center_x = minx + cx * width
        center_y = miny + cy * height
        half_w = max(w * width * scale / 2.0, 0.5)
        half_h = max(h * height * scale / 2.0, 0.5)
        candidate = box(
            center_x - half_w,
            center_y - half_h,
            center_x + half_w,
            center_y + half_h,
        )
        clipped = candidate.intersection(parcel_utm)
        if clipped.is_empty:
            continue
        parts = list(clipped.geoms) if clipped.geom_type == "MultiPolygon" else [clipped]
        for part in parts:
            if not isinstance(part, Polygon) or part.area <= 0:
                continue
            polygons.append((part, round(part.area, 1)))
    return polygons


def _features_for_slots(
    parcel_utm: BaseGeometry,
    utm_crs: CRS,
    *,
    class_code: int,
    slots: Sequence[tuple[float, float, float, float]],
    indexes: Sequence[int],
    target_area_m2: float,
    base_confidence: float,
) -> list[dict[str, Any]]:
    features: list[dict[str, Any]] = []
    for index, (polygon, area) in enumerate(
        _slot_polygons(parcel_utm, utm_crs, slots, indexes, target_area_m2)
    ):
        geometry_4326 = transform_geometry(polygon, utm_crs, _WGS84)
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "class_code": class_code,
                    "area_m2": area,
                    "confidence": round(max(0.55, base_confidence - 0.03 * index), 2),
                },
                "geometry": _geometry_payload(geometry_4326),
            }
        )
    return features


def synthetic_detections(
    parcel_geom: dict[str, Any],
    parcel_area_ha: float,
    profile: DemoProfile,
) -> list[dict[str, Any]]:
    """Generate deterministic detection features inside ``parcel_geom`` (EPSG:4326)."""
    parcel_4326 = shape(parcel_geom)
    utm_crs = utm_crs_for(parcel_4326)
    parcel_utm = transform_geometry(parcel_4326, _WGS84, utm_crs)
    if parcel_utm.is_empty:
        return []
    if parcel_utm.geom_type == "MultiPolygon":
        parcel_utm = unary_union(list(parcel_utm.geoms))
    parcel_area_m2 = max(parcel_area_ha, 0.0001) * 10_000.0

    features: list[dict[str, Any]] = []
    features.extend(
        _features_for_slots(
            parcel_utm,
            utm_crs,
            class_code=3,
            slots=_WATER_SLOTS,
            indexes=_water_slot_indexes(profile),
            target_area_m2=parcel_area_m2 * profile.water_pct / 100.0,
            base_confidence=0.94,
        )
    )
    features.extend(
        _features_for_slots(
            parcel_utm,
            utm_crs,
            class_code=4,
            slots=_WET_SOIL_SLOTS,
            indexes=(0,),
            target_area_m2=parcel_area_m2 * profile.wet_soil_pct / 100.0,
            base_confidence=0.82,
        )
    )
    features.extend(
        _features_for_slots(
            parcel_utm,
            utm_crs,
            class_code=6,
            slots=_GAP_SLOTS,
            indexes=tuple(range(min(profile.gap_zones, len(_GAP_SLOTS)))),
            target_area_m2=parcel_area_m2 * profile.gap_pct / 100.0,
            base_confidence=0.86,
        )
    )
    features.extend(
        _features_for_slots(
            parcel_utm,
            utm_crs,
            class_code=5,
            slots=_WEED_SLOTS,
            indexes=(0,),
            target_area_m2=parcel_area_m2 * profile.weed_pct / 100.0,
            base_confidence=0.78,
        )
    )
    return features


def _detection_union_utm(
    features: Sequence[dict[str, Any]],
    utm_crs: CRS,
    class_code: int = 3,
) -> BaseGeometry:
    geometries: list[BaseGeometry] = []
    for feature in features:
        properties = feature.get("properties") or {}
        geometry = feature.get("geometry")
        if properties.get("class_code") != class_code or not geometry:
            continue
        geom_4326 = shape(geometry)
        if geom_4326.is_empty:
            continue
        geometries.append(transform_geometry(geom_4326, _WGS84, utm_crs))
    if not geometries:
        return Polygon()
    return unary_union(geometries)


def _diff_layer(
    geometry_utm: BaseGeometry,
    utm_crs: CRS,
) -> dict[str, Any]:
    features: list[dict[str, Any]] = []
    if not geometry_utm.is_empty:
        polygons: list[Polygon]
        if geometry_utm.geom_type == "Polygon":
            polygons = [geometry_utm]
        elif geometry_utm.geom_type == "MultiPolygon":
            polygons = [part for part in geometry_utm.geoms if isinstance(part, Polygon)]
        else:
            polygons = [
                part
                for part in getattr(geometry_utm, "geoms", [])
                if isinstance(part, Polygon) and part.area > 0
            ]
        for polygon in polygons:
            if polygon.area <= 0:
                continue
            geom_4326 = transform_geometry(polygon, utm_crs, _WGS84)
            features.append(
                {
                    "type": "Feature",
                    "properties": {
                        "class_code": 3,
                        "area_m2": round(polygon.area, 1),
                        "confidence": None,
                    },
                    "geometry": _geometry_payload(geom_4326),
                }
            )
    total = round(sum(float(feature["properties"]["area_m2"]) for feature in features), 1)
    return {
        "area_m2": total,
        "zones": len(features),
        "geojson": {"type": "FeatureCollection", "features": features},
    }


def compare_water_features(
    parcel_geom: dict[str, Any],
    features_a: Sequence[dict[str, Any]],
    features_b: Sequence[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Compute appeared/disappeared/persistent water polygons in UTM, output in 4326."""
    parcel_4326 = shape(parcel_geom)
    utm_crs = utm_crs_for(parcel_4326)
    union_a = _detection_union_utm(features_a, utm_crs)
    union_b = _detection_union_utm(features_b, utm_crs)

    appeared = union_b.difference(union_a) if not union_b.is_empty else Polygon()
    disappeared = union_a.difference(union_b) if not union_a.is_empty else Polygon()
    persistent = union_a.intersection(union_b) if not union_a.is_empty and not union_b.is_empty else Polygon()

    return {
        "appeared": _diff_layer(appeared, utm_crs),
        "disappeared": _diff_layer(disappeared, utm_crs),
        "persistent": _diff_layer(persistent, utm_crs),
    }


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def synthetic_weather_events(
    flights: Sequence[tuple[datetime, str]],
) -> list[tuple[datetime, float]]:
    """Derive deterministic rain events so post-rain charts have 24 h / 72 h points."""
    if not flights:
        return []

    sorted_flights = sorted(((_as_utc(flown_at), flight_type) for flown_at, flight_type in flights))
    post_rain = [flown_at for flown_at, flight_type in sorted_flights if flight_type == "post_rain"]

    events: dict[datetime, float] = {}
    if post_rain:
        for index, flown_at in enumerate(post_rain):
            hours_before = 24 if index == 0 else 72
            events[flown_at - timedelta(hours=hours_before)] = 0.0
        earliest = min(events) - timedelta(days=5)
        events[earliest] = 0.0
        amounts = (3.4, 22.8, 14.6)
        ordered = sorted(events)
        return [
            (recorded_at, amounts[index] if index < len(amounts) else round(4.0 + index * 1.7, 1))
            for index, recorded_at in enumerate(ordered)
        ]

    latest = sorted_flights[-1][0]
    return [
        (latest - timedelta(days=4), 5.2),
        (latest - timedelta(hours=24), 12.8),
    ]


def demo_weather_amounts(count: int) -> list[float]:
    """Deterministic rainfall amounts for arbitrary extra events."""
    return [round(2.0 + ((index * 7) % 21) * 1.1, 1) for index in range(count)]
