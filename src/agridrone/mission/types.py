"""Pure mission-plan data types and canonical mission JSON helpers."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry

FORMAT_VERSION = 1
CaptureMode = Literal["hover", "fly_through"]


@dataclass(frozen=True, slots=True)
class MissionParams:
    """Planner inputs (defaults are sensible for Mini 2 photogrammetry)."""

    altitude_m: float = 80.0
    front_overlap: float = 0.70
    side_overlap: float = 0.75
    max_speed_ms: float = 6.0
    line_angle_deg: float | None = None
    buffer_m: float = 5.0
    gimbal_pitch_deg: float = -90.0
    capture_mode: CaptureMode = "hover"
    usable_flight_min: float = 18.0
    home_reserve_min: float = 2.0
    turn_penalty_s: float = 8.0
    max_altitude_m: float = 120.0
    max_distance_m: float = 500.0
    min_battery_pct_to_continue: float = 30.0


@dataclass(frozen=True, slots=True)
class PhotoPoint:
    """One camera trigger point in WGS84 (contract §6)."""

    index: int
    lon: float
    lat: float
    leg: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "lon": self.lon,
            "lat": self.lat,
            "leg": self.leg,
        }


@dataclass(frozen=True, slots=True)
class Leg:
    """A straight flight leg covering a contiguous range of photo points."""

    index: int
    start_point: int
    end_point: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "start_point": self.start_point,
            "end_point": self.end_point,
        }


@dataclass(frozen=True, slots=True)
class BatterySplit:
    """Contiguous photo-point range flown on one battery."""

    battery: int
    first_point: int
    last_point: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "battery": self.battery,
            "first_point": self.first_point,
            "last_point": self.last_point,
        }


@dataclass(frozen=True, slots=True)
class LineFeature:
    """Line geometry for preview/export in WGS84."""

    leg_index: int
    coordinates: tuple[tuple[float, float], tuple[float, float]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "leg_index": self.leg_index,
            "coordinates": [[lon, lat] for lon, lat in self.coordinates],
        }


@dataclass(frozen=True, slots=True)
class MissionPlan:
    """Pure result of ``plan_grid``; serialization is done explicitly per sink."""

    parcel_id: str | None
    name: str
    altitude_m: float
    speed_ms: float
    gimbal_pitch_deg: float
    capture_mode: str
    photo_points: tuple[PhotoPoint, ...]
    legs: tuple[Leg, ...]
    battery_splits: tuple[BatterySplit, ...]
    geofence: dict[str, Any]
    limits: dict[str, Any]
    estimates: dict[str, int | float]
    lines: tuple[LineFeature, ...]
    gsd_cm: float
    path_length_m: float
    params: dict[str, Any] = field(default_factory=dict)

    @property
    def photo_count(self) -> int:
        return len(self.photo_points)

    def __getitem__(self, key: str) -> Any:
        """Mapping-style access for compact callers and experiments."""
        if key == "format_version":
            return FORMAT_VERSION
        if key == "photo_points":
            return [point.to_dict() for point in self.photo_points]
        if key == "legs":
            return [leg.to_dict() for leg in self.legs]
        if key == "battery_splits":
            return [split.to_dict() for split in self.battery_splits]
        if key == "lines":
            return [line.to_dict() for line in self.lines]
        if key == "parcel_id":
            return self.parcel_id
        if key in self.__dataclass_fields__:
            return getattr(self, key)
        raise KeyError(key)

    def canonical_body(self, *, mission_id: str, name: str | None = None) -> dict[str, Any]:
        """Build the exact DroneApp ``format_version=1`` body without ``sha256``."""
        return {
            "format_version": FORMAT_VERSION,
            "mission_id": str(mission_id),
            "parcel_id": self.parcel_id or "",
            "name": name if name is not None else self.name,
            "altitude_m": round(float(self.altitude_m), 2),
            "speed_ms": round(float(self.speed_ms), 2),
            "gimbal_pitch_deg": round(float(self.gimbal_pitch_deg), 1),
            "capture_mode": self.capture_mode,
            "photo_points": [point.to_dict() for point in self.photo_points],
            "legs": [leg.to_dict() for leg in self.legs],
            "battery_splits": [split.to_dict() for split in self.battery_splits],
            "geofence": self.geofence,
            "limits": dict(self.limits),
            "estimates": dict(self.estimates),
        }

    def signed_payload(self, *, mission_id: str, name: str | None = None) -> dict[str, Any]:
        """Return the DroneApp mission JSON with a canonical ``sha256``."""
        body = self.canonical_body(mission_id=mission_id, name=name)
        return {**body, "sha256": compute_mission_sha256(body)}

    def preview_dict(self) -> dict[str, Any]:
        """Preview/UI payload: plan fields plus line geometry and GSD."""
        body = self.canonical_body(mission_id="", name=self.name)
        body.pop("mission_id")
        body.pop("sha256", None)
        body["gsd_cm"] = round(float(self.gsd_cm), 3)
        body["path_length_m"] = round(float(self.path_length_m), 2)
        body["lines"] = [line.to_dict() for line in self.lines]
        return body


def canonical_json(payload: dict[str, Any]) -> str:
    """Canonical JSON used by the DroneApp/DroneAPI mission hash."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_mission_sha256(body: dict[str, Any]) -> str:
    """SHA-256 over canonical JSON after removing ``sha256``."""
    unsigned = {key: value for key, value in body.items() if key != "sha256"}
    return hashlib.sha256(canonical_json(unsigned).encode("utf-8")).hexdigest()


def validate_mission_payload(payload: dict[str, Any]) -> None:
    """Validate format version, required keys, canonical hash and geofence."""
    if payload.get("format_version") != FORMAT_VERSION:
        raise ValueError(f"Unsupported mission format_version: {payload.get('format_version')!r}")
    required = {
        "format_version",
        "mission_id",
        "parcel_id",
        "name",
        "sha256",
        "altitude_m",
        "speed_ms",
        "gimbal_pitch_deg",
        "capture_mode",
        "photo_points",
        "legs",
        "battery_splits",
        "geofence",
        "limits",
        "estimates",
    }
    missing = required - set(payload)
    if missing:
        raise ValueError(f"Mission JSON is missing keys: {sorted(missing)}")
    expected = compute_mission_sha256(payload)
    if payload["sha256"] != expected:
        raise ValueError("Mission sha256 does not match its canonical JSON content")
    geofence_payload = payload.get("geofence")
    if not isinstance(geofence_payload, dict):
        raise ValueError("Mission geofence must be a GeoJSON geometry object")
    geofence: BaseGeometry = shape(geofence_payload)
    if geofence.is_empty:
        raise ValueError("Mission geofence is empty")
    for point in payload.get("photo_points", []):
        lon, lat = float(point["lon"]), float(point["lat"])
        if not geofence.covers(shape({"type": "Point", "coordinates": [lon, lat]})):
            raise ValueError(f"Photo point {point.get('index')} is outside the mission geofence")


def mission_params_to_dict(params: MissionParams) -> dict[str, Any]:
    """Serialize planner parameters for storage/preview."""
    payload = asdict(params)
    payload["capture_mode"] = str(params.capture_mode)
    return payload
