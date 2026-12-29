"""Flight-grid planner for polygon parcels (step 14, pure geometry)."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

import shapely
from pyproj import Transformer
from shapely.geometry import (
    GeometryCollection,
    LineString,
    MultiLineString,
    MultiPolygon,
    Polygon,
    mapping,
    shape,
)
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from agridrone.geo.crs import WGS84, to_4326, to_utm, utm_crs_for
from agridrone.mission.camera import MINI_2, CameraProfile
from agridrone.mission.estimate import estimate_mission
from agridrone.mission.types import (
    FORMAT_VERSION,
    Leg,
    LineFeature,
    MissionParams,
    MissionPlan,
    PhotoPoint,
    mission_params_to_dict,
)

ALIASES: dict[str, str] = {
    "angle": "line_angle_deg",
    "angle_deg": "line_angle_deg",
    "max_speed": "max_speed_ms",
    "speed_ms": "max_speed_ms",
    "overlap_front": "front_overlap",
    "overlap_forward": "front_overlap",
    "overlap_side": "side_overlap",
    "buffer": "buffer_m",
}


def _parse_params(params: MissionParams | Mapping[str, Any] | None) -> MissionParams:
    if params is None:
        return MissionParams()
    if isinstance(params, MissionParams):
        return params
    normalized: dict[str, Any] = {}
    valid_fields = set(MissionParams.__dataclass_fields__)
    for key, value in params.items():
        target = ALIASES.get(key, key)
        if target in valid_fields and value is not None:
            normalized[target] = value
    return MissionParams(**normalized)


def validate_params(params: MissionParams) -> None:
    """Validate planner safety and overlap bounds."""
    if params.altitude_m <= 0:
        raise ValueError("Altitude must be positive")
    if params.max_altitude_m <= 0 or params.max_altitude_m > 120:
        raise ValueError("max_altitude_m must be in (0, 120] (EU limit)")
    if params.altitude_m > params.max_altitude_m:
        raise ValueError("Altitude exceeds max_altitude_m")
    if not 0.0 <= params.front_overlap < 1.0:
        raise ValueError("front_overlap must be in [0, 1)")
    if not 0.0 <= params.side_overlap < 1.0:
        raise ValueError("side_overlap must be in [0, 1)")
    if params.max_speed_ms <= 0:
        raise ValueError("max_speed_ms must be positive")
    if params.buffer_m < 0:
        raise ValueError("buffer_m must be non-negative")
    if not -90.0 <= params.gimbal_pitch_deg <= 20.0:
        raise ValueError("gimbal_pitch_deg must be between -90 and 20")
    if params.capture_mode not in {"hover", "fly_through"}:
        raise ValueError("capture_mode must be hover or fly_through")
    if params.usable_flight_min <= 0:
        raise ValueError("usable_flight_min must be positive")
    if params.home_reserve_min < 0 or params.home_reserve_min >= params.usable_flight_min:
        raise ValueError("home_reserve_min must be in [0, usable_flight_min)")
    if params.turn_penalty_s < 0:
        raise ValueError("turn_penalty_s must be non-negative")
    if params.max_distance_m <= 0:
        raise ValueError("max_distance_m must be positive")
    if not 0.0 <= params.min_battery_pct_to_continue <= 100.0:
        raise ValueError("min_battery_pct_to_continue must be in [0, 100]")


def _parse_parcel(parcel: dict[str, Any] | BaseGeometry) -> Polygon | MultiPolygon:
    if isinstance(parcel, BaseGeometry):
        geometry = parcel
    elif isinstance(parcel, dict):
        payload: Any = parcel
        if payload.get("type") == "FeatureCollection":
            features = payload.get("features") or []
            if not features:
                raise ValueError("Parcel FeatureCollection is empty")
            payload = features[0]["geometry"]
        elif payload.get("type") == "Feature":
            payload = payload["geometry"]
        geometry = shape(payload)
    else:
        raise TypeError("parcel must be a GeoJSON geometry or Shapely geometry")
    if not geometry.is_valid:
        geometry = shapely.make_valid(geometry)
    if isinstance(geometry, (Polygon, MultiPolygon)):
        polygon = geometry
    elif isinstance(geometry, GeometryCollection):
        polygons = [part for part in geometry.geoms if isinstance(part, Polygon)]
        if not polygons:
            raise ValueError("Parcel geometry contains no polygon")
        merged = unary_union(polygons)
        if isinstance(merged, Polygon):
            polygon = MultiPolygon([merged])
        elif isinstance(merged, MultiPolygon):
            polygon = merged
        else:
            raise ValueError("Parcel geometry contains no polygon")
    else:
        raise ValueError("Parcel geometry must be a Polygon or MultiPolygon")
    if polygon.is_empty or polygon.area <= 0:
        raise ValueError("Parcel geometry is empty")
    return polygon


def _round_coordinates(value: Any, digits: int = 8) -> Any:
    if isinstance(value, (list, tuple)):
        return [_round_coordinates(item, digits) for item in value]
    if isinstance(value, (int, float)):
        return round(float(value), digits)
    return value


def _geometry_to_geojson(geometry: BaseGeometry) -> dict[str, Any]:
    raw = mapping(geometry)
    return {
        "type": raw["type"],
        "coordinates": _round_coordinates(raw["coordinates"]),
    }


def _project_range(geometry: BaseGeometry, u: tuple[float, float]) -> tuple[float, float]:
    if isinstance(geometry, Polygon):
        coords = list(geometry.exterior.coords)
    elif isinstance(geometry, MultiPolygon):
        coords = [coord for polygon in geometry.geoms for coord in polygon.exterior.coords]
    else:
        coords = []
    values = [u[0] * x + u[1] * y for x, y in coords]
    return min(values), max(values)


def _extract_segments(geometry: BaseGeometry) -> list[LineString]:
    if geometry.is_empty:
        return []
    if isinstance(geometry, LineString):
        return [geometry] if geometry.length > 1e-6 else []
    if isinstance(geometry, MultiLineString):
        return [part for part in geometry.geoms if part.length > 1e-6]
    if isinstance(geometry, GeometryCollection):
        segments: list[LineString] = []
        for part in geometry.geoms:
            segments.extend(_extract_segments(part))
        return segments
    return []


def _line_angle(parcel_utm: Polygon | MultiPolygon, angle_deg: float | None) -> float:
    if angle_deg is not None:
        angle = math.radians(angle_deg)
    else:
        rectangle = parcel_utm.minimum_rotated_rectangle
        if not isinstance(rectangle, Polygon):
            return 0.0
        coords = list(rectangle.exterior.coords)
        edges = [(coords[i + 1][0] - coords[i][0], coords[i + 1][1] - coords[i][1]) for i in range(4)]
        longest = max(edges, key=lambda edge: edge[0] ** 2 + edge[1] ** 2)
        angle = math.atan2(longest[1], longest[0])
    # Flight lines are undirected; normalize to [-pi/2, pi/2).
    return ((angle + math.pi / 2.0) % math.pi) - math.pi / 2.0


def _segment_endpoints(
    segment: LineString,
    u: tuple[float, float],
    *,
    forward: bool,
) -> tuple[tuple[float, float], tuple[float, float]]:
    coords = [(float(x), float(y)) for x, y in segment.coords]
    projected = [(u[0] * x + u[1] * y, (x, y)) for x, y in coords]
    low = min(projected, key=lambda item: item[0])
    high = max(projected, key=lambda item: item[0])
    return (low[1], high[1]) if forward else (high[1], low[1])


def plan_grid(
    parcel_4326: dict[str, Any] | BaseGeometry,
    params: MissionParams | Mapping[str, Any] | None = None,
    *,
    parcel_id: str | None = None,
    name: str | None = None,
    camera: CameraProfile = MINI_2,
) -> MissionPlan:
    """Plan a boustrophedon photo grid over a parcel.

    All metric geometry (buffers, clipping, spacing) happens in the parcel's
    UTM zone; outputs are converted back to WGS84 EPSG:4326.
    """
    config = _parse_params(params)
    validate_params(config)
    parcel_wgs84 = _parse_parcel(parcel_4326)
    parcel_utm_geom = to_utm(parcel_wgs84)
    if not isinstance(parcel_utm_geom, (Polygon, MultiPolygon)):
        raise ValueError("Parcel geometry must be polygonal")
    parcel_utm = parcel_utm_geom
    crs = utm_crs_for(parcel_wgs84)
    flight_area = parcel_utm.buffer(config.buffer_m) if config.buffer_m > 0 else parcel_utm
    if flight_area.is_empty:
        raise ValueError("Buffered parcel is empty")
    # Keep photo points strictly inside the geofence (avoid boundary rounding).
    clip_area: Polygon | MultiPolygon = flight_area.buffer(-0.01)
    if clip_area.is_empty:
        clip_area = flight_area

    angle = _line_angle(parcel_utm, config.line_angle_deg)
    u = (math.cos(angle), math.sin(angle))
    n = (-math.sin(angle), math.cos(angle))
    footprint_across, footprint_along = camera.footprint_m(config.altitude_m)
    side_step = footprint_across * (1.0 - config.side_overlap)
    front_step = footprint_along * (1.0 - config.front_overlap)
    if side_step <= 0 or front_step <= 0:
        raise ValueError("Overlap leaves no positive line/photo spacing")
    speed_ms = min(config.max_speed_ms, front_step / camera.min_photo_interval_s)
    gsd = camera.gsd_cm(config.altitude_m)

    # Lines are placed across the parcel's projected width, centered so edge
    # margins stay <= one spacing, then clipped against parcel+buffer.
    origin = parcel_utm.centroid
    origin_u = u[0] * origin.x + u[1] * origin.y
    origin_n = n[0] * origin.x + n[1] * origin.y
    s_min_abs, s_max_abs = _project_range(parcel_utm, n)
    t_min_abs, t_max_abs = _project_range(flight_area, u)
    s_min, s_max = s_min_abs - origin_n, s_max_abs - origin_n
    t_min_flight, t_max_flight = t_min_abs - origin_u, t_max_abs - origin_u
    s_range = s_max - s_min
    line_count = math.floor(s_range / side_step + 1e-9) + 1
    if line_count < 1:
        line_count = 1
    line_span = (line_count - 1) * side_step
    if line_span > s_range and line_count > 1:
        line_count -= 1
        line_span = (line_count - 1) * side_step
    s_margin = max(0.0, (s_range - line_span) / 2.0)
    s_positions = [s_min + s_margin + index * side_step for index in range(line_count)]

    transformer = Transformer.from_crs(crs, WGS84, always_xy=True)

    def to_wgs84(x: float, y: float) -> tuple[float, float]:
        lon, lat = transformer.transform(x, y)
        return round(float(lon), 8), round(float(lat), 8)

    def line_point(s: float, t: float) -> tuple[float, float]:
        return (
            origin.x + t * u[0] + s * n[0],
            origin.y + t * u[1] + s * n[1],
        )

    line_segments: list[tuple[float, int, LineString]] = []
    extension = max(10.0, config.buffer_m + side_step)
    for line_index, s in enumerate(s_positions):
        start = line_point(s, t_min_flight - extension)
        end = line_point(s, t_max_flight + extension)
        intersection = LineString([start, end]).intersection(clip_area)
        segments = _extract_segments(intersection)
        for segment in segments:
            line_segments.append((s, line_index, segment))
        # Keep deterministic order inside each line; sweep direction is below.
        line_segments.sort(key=lambda item: (item[0], item[1]))

    # Group by line and alternate sweep direction (boustrophedon).
    by_line: dict[int, list[LineString]] = {index: [] for index in range(line_count)}
    for _s, line_index, segment in line_segments:
        by_line.setdefault(line_index, []).append(segment)

    photo_points: list[PhotoPoint] = []
    legs: list[Leg] = []
    line_features: list[LineFeature] = []
    route_utm: list[tuple[float, float]] = []
    for line_index in sorted(by_line):
        forward = line_index % 2 == 0
        segments = by_line[line_index]
        segments.sort(
            key=lambda segment: u[0] * segment.centroid.x + u[1] * segment.centroid.y,
            reverse=not forward,
        )
        for segment in segments:
            segment_start, segment_end = _segment_endpoints(segment, u, forward=forward)
            dx = segment_end[0] - segment_start[0]
            dy = segment_end[1] - segment_start[1]
            length = math.hypot(dx, dy)
            if length <= 1e-6:
                continue
            count = math.floor((length + 1e-9) / front_step) + 1
            if count < 1:
                count = 1
            span = (count - 1) * front_step
            if span > length and count > 1:
                count -= 1
                span = (count - 1) * front_step
            margin = max(0.0, (length - span) / 2.0)
            first_index = len(photo_points)
            leg_index = len(legs)
            for k in range(count):
                along = margin + k * front_step
                fraction = min(1.0, max(0.0, along / length))
                x = segment_start[0] + dx * fraction
                y = segment_start[1] + dy * fraction
                route_utm.append((x, y))
                lon, lat = to_wgs84(x, y)
                photo_points.append(PhotoPoint(index=len(photo_points), lon=lon, lat=lat, leg=leg_index))
            last_index = len(photo_points) - 1
            legs.append(Leg(index=leg_index, start_point=first_index, end_point=last_index))
            lon_start, lat_start = to_wgs84(*segment_start)
            lon_end, lat_end = to_wgs84(*segment_end)
            line_features.append(
                LineFeature(
                    leg_index=leg_index,
                    coordinates=((lon_start, lat_start), (lon_end, lat_end)),
                )
            )

    if not photo_points:
        raise ValueError("Planner produced no photo points; check parcel/altitude/overlaps")

    estimate = estimate_mission(
        route_utm,
        legs,
        speed_ms=speed_ms,
        usable_flight_min=config.usable_flight_min,
        home_reserve_min=config.home_reserve_min,
        turn_penalty_s=config.turn_penalty_s,
    )
    geofence = _geometry_to_geojson(to_4326(flight_area, crs))
    limits = {
        "max_altitude_m": round(config.max_altitude_m),
        "max_distance_m": round(config.max_distance_m),
        "min_battery_pct_to_continue": round(config.min_battery_pct_to_continue),
    }
    estimates: dict[str, int | float] = {
        "duration_min": estimate.duration_min,
        "photos": estimate.photos,
        "batteries": estimate.batteries,
    }
    return MissionPlan(
        parcel_id=str(parcel_id) if parcel_id is not None else None,
        name=name or f"Parcelă — {round(config.altitude_m)} m",
        altitude_m=round(float(config.altitude_m), 2),
        speed_ms=round(float(speed_ms), 2),
        gimbal_pitch_deg=round(float(config.gimbal_pitch_deg), 1),
        capture_mode=config.capture_mode,
        photo_points=tuple(photo_points),
        legs=tuple(legs),
        battery_splits=estimate.battery_splits,
        geofence=geofence,
        limits=limits,
        estimates=estimates,
        lines=tuple(line_features),
        gsd_cm=round(float(gsd), 3),
        path_length_m=estimate.path_length_m,
        params=mission_params_to_dict(config),
    )


__all__ = ["FORMAT_VERSION", "MissionParams", "plan_grid", "validate_params"]
