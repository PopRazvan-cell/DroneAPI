"""Pure capture-summary calculations."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from shapely.geometry import MultiPoint, shape

from agridrone.geo.crs import to_utm


@dataclass(frozen=True, slots=True)
class MediaRecord:
    captured_at: datetime | None
    latitude: float | None
    longitude: float | None
    altitude_m: float | None
    media_type: str
    warnings: tuple[str, ...] = field(default_factory=tuple)
    accepted: bool = True
    rejection_reason: str | None = None
    filename: str | None = None


def capture_summary(records: list[MediaRecord], parcel_geojson: dict[str, Any]) -> dict[str, Any]:
    """Aggregate media records into the flight capture summary."""
    accepted = [record for record in records if record.accepted]
    times = [record.captured_at for record in accepted if record.captured_at is not None]
    altitudes = [record.altitude_m for record in accepted if record.altitude_m is not None]
    points = [
        (record.longitude, record.latitude)
        for record in accepted
        if record.longitude is not None and record.latitude is not None
    ]

    coverage_pct = 0.0
    if len(points) >= 3:
        parcel = shape(parcel_geojson)
        parcel_utm = to_utm(parcel)
        hull_utm = to_utm(MultiPoint(points).convex_hull)
        if parcel_utm.area > 0:
            coverage_pct = hull_utm.intersection(parcel_utm).area / parcel_utm.area * 100.0

    warning_counts: dict[str, int] = {}
    for record in records:
        for warning in record.warnings:
            warning_counts[warning] = warning_counts.get(warning, 0) + 1

    rejected = [record for record in records if not record.accepted]
    return {
        "media_count": len(accepted),
        "photo_count": sum(1 for record in accepted if record.media_type == "photo"),
        "video_count": sum(1 for record in accepted if record.media_type == "video"),
        "rejected_count": len(rejected),
        "rejected_reasons": [
            {"filename": record.filename, "reason": record.rejection_reason} for record in rejected
        ],
        "capture_start": min(times).isoformat() if times else None,
        "capture_end": max(times).isoformat() if times else None,
        "avg_altitude_m": sum(altitudes) / len(altitudes) if altitudes else None,
        "coverage_pct": round(coverage_pct, 2),
        "gps_count": len(points),
        "without_gps_count": sum(
            1 for record in accepted if record.latitude is None or record.longitude is None
        ),
        "warning_counts": warning_counts,
    }
