"""Mission exports: internal JSON, KML and Litchi-compatible CSV."""

from __future__ import annotations

import csv
import io
import json
import math
from collections.abc import Mapping, Sequence
from typing import Any
from xml.etree import ElementTree as ET

KML_NS = "http://www.opengis.net/kml/2.2"

# Official Litchi CSV reference header (metric units), verified 2026-12-29 against
# litchiutilities.com/docs/litchiCsv.php and the 46-column OpenDroneKit reference.
LITCHI_COLUMNS: tuple[str, ...] = (
    "latitude",
    "longitude",
    "altitude(m)",
    "heading(deg)",
    "curvesize(m)",
    "rotationdir",
    "gimbalmode",
    "gimbalpitchangle",
    "actiontype1",
    "actionparam1",
    "actiontype2",
    "actionparam2",
    "actiontype3",
    "actionparam3",
    "actiontype4",
    "actionparam4",
    "actiontype5",
    "actionparam5",
    "actiontype6",
    "actionparam6",
    "actiontype7",
    "actionparam7",
    "actiontype8",
    "actionparam8",
    "actiontype9",
    "actionparam9",
    "actiontype10",
    "actionparam10",
    "actiontype11",
    "actionparam11",
    "actiontype12",
    "actionparam12",
    "actiontype13",
    "actionparam13",
    "actiontype14",
    "actionparam14",
    "actiontype15",
    "actionparam15",
    "altitudemode",
    "speed(m/s)",
    "poi_latitude",
    "poi_longitude",
    "poi_altitude(m)",
    "poi_altitudemode",
    "photo_timeinterval",
    "photo_distinterval",
)


def export_mission_json(payload: Mapping[str, Any]) -> str:
    """Pretty-print the internal/DroneApp mission JSON deterministically."""
    return json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n"


def _line_coordinates(
    payload: Mapping[str, Any],
    lines: Sequence[Mapping[str, Any]] | None,
) -> list[tuple[int, list[list[float]]]]:
    if lines:
        result: list[tuple[int, list[list[float]]]] = []
        for item in lines:
            coordinates = item.get("coordinates", [])
            rectified: list[list[float]] = []
            for point in coordinates:
                if len(point) >= 2:
                    rectified.append([float(point[0]), float(point[1])])
            if len(rectified) >= 2:
                result.append((int(item.get("leg_index", len(result))), rectified))
        if result:
            return result
    # Fallback: derive straight lines between the first and last photo of each leg.
    photos = payload.get("photo_points", [])
    derived: list[tuple[int, list[list[float]]]] = []
    for leg in payload.get("legs", []):
        start, end = int(leg["start_point"]), int(leg["end_point"])
        if not (0 <= start < len(photos) and 0 <= end < len(photos)):
            continue
        p0 = [float(photos[start]["lon"]), float(photos[start]["lat"])]
        p1 = [float(photos[end]["lon"]), float(photos[end]["lat"])]
        if p0 != p1:
            derived.append((int(leg["index"]), [p0, p1]))
    return derived


def export_kml(payload: Mapping[str, Any], lines: Sequence[Mapping[str, Any]] | None = None) -> str:
    """Export flight lines, photo points and battery boundaries as KML 2.2."""
    ET.register_namespace("", KML_NS)
    kml = ET.Element(f"{{{KML_NS}}}kml")
    document = ET.SubElement(kml, f"{{{KML_NS}}}Document")
    name = ET.SubElement(document, f"{{{KML_NS}}}name")
    name.text = f"AgriDrone mission — {payload.get('name', 'mission')}"
    description = ET.SubElement(document, f"{{{KML_NS}}}description")
    description.text = (
        f"format_version={payload.get('format_version')} · "
        f"altitude={payload.get('altitude_m')} m · "
        f"photos={len(payload.get('photo_points', []))} · "
        f"batteries={payload.get('estimates', {}).get('batteries', '?')}"
    )
    altitude = float(payload.get("altitude_m", 0.0))

    folder_lines = ET.SubElement(document, f"{{{KML_NS}}}Folder")
    ET.SubElement(folder_lines, f"{{{KML_NS}}}name").text = "Flight lines"
    for leg_index, coords in _line_coordinates(payload, lines):
        placemark = ET.SubElement(folder_lines, f"{{{KML_NS}}}Placemark")
        ET.SubElement(placemark, f"{{{KML_NS}}}name").text = f"Leg {leg_index}"
        linestring = ET.SubElement(placemark, f"{{{KML_NS}}}LineString")
        ET.SubElement(linestring, f"{{{KML_NS}}}tessellate").text = "1"
        ET.SubElement(linestring, f"{{{KML_NS}}}altitudeMode").text = "relativeToGround"
        coordinate_text = " ".join(f"{lon:.8f},{lat:.8f},{altitude:.2f}" for lon, lat in coords)
        ET.SubElement(linestring, f"{{{KML_NS}}}coordinates").text = coordinate_text

    folder_points = ET.SubElement(document, f"{{{KML_NS}}}Folder")
    ET.SubElement(folder_points, f"{{{KML_NS}}}name").text = "Photo points"
    for index, point in enumerate(payload.get("photo_points", [])):
        placemark = ET.SubElement(folder_points, f"{{{KML_NS}}}Placemark")
        ET.SubElement(placemark, f"{{{KML_NS}}}name").text = f"Photo {point.get('index', index)}"
        point_geom = ET.SubElement(placemark, f"{{{KML_NS}}}Point")
        ET.SubElement(point_geom, f"{{{KML_NS}}}altitudeMode").text = "relativeToGround"
        ET.SubElement(
            point_geom, f"{{{KML_NS}}}coordinates"
        ).text = f"{float(point['lon']):.8f},{float(point['lat']):.8f},{altitude:.2f}"

    folder_batteries = ET.SubElement(document, f"{{{KML_NS}}}Folder")
    ET.SubElement(folder_batteries, f"{{{KML_NS}}}name").text = "Battery splits"
    photos = payload.get("photo_points", [])
    for split in payload.get("battery_splits", []):
        placemark = ET.SubElement(folder_batteries, f"{{{KML_NS}}}Placemark")
        ET.SubElement(
            placemark, f"{{{KML_NS}}}name"
        ).text = f"Battery {split['battery']}: points {split['first_point']}–{split['last_point']}"
        first, last = int(split["first_point"]), int(split["last_point"])
        if 0 <= first < len(photos) and 0 <= last < len(photos):
            p0, p1 = photos[first], photos[last]
            point_geom = ET.SubElement(placemark, f"{{{KML_NS}}}Point")
            ET.SubElement(
                point_geom, f"{{{KML_NS}}}coordinates"
            ).text = f"{float(p0['lon']):.8f},{float(p0['lat']):.8f},{altitude:.2f}"
            # Last photo location recorded as description for the resume point.
            description = ET.SubElement(placemark, f"{{{KML_NS}}}description")
            description.text = (
                f"resume after battery swap at point {last + 1} "
                f"({float(p1['lon']):.8f}, {float(p1['lat']):.8f})"
            )
    return ET.tostring(kml, encoding="unicode", xml_declaration=True)


def _heading_deg(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """Approximate compass heading (0=N, 90=E) between nearby WGS84 points."""
    mean_lat = math.radians((lat1 + lat2) / 2.0)
    dx = (lon2 - lon1) * math.cos(mean_lat)
    dy = lat2 - lat1
    if abs(dx) < 1e-12 and abs(dy) < 1e-12:
        return 0.0
    return (math.degrees(math.atan2(dx, dy)) + 360.0) % 360.0


def _leg_headings(payload: Mapping[str, Any]) -> dict[int, float]:
    photos = payload.get("photo_points", [])
    headings: dict[int, float] = {}
    by_leg: dict[int, list[Mapping[str, Any]]] = {}
    for point in photos:
        by_leg.setdefault(int(point["leg"]), []).append(point)
    for leg_index, points in by_leg.items():
        if len(points) >= 2:
            headings[leg_index] = _heading_deg(
                float(points[0]["lon"]),
                float(points[0]["lat"]),
                float(points[-1]["lon"]),
                float(points[-1]["lat"]),
            )
        else:
            headings[leg_index] = 0.0
    return headings


def export_litchi_csv(payload: Mapping[str, Any]) -> str:
    """Export photo waypoints in Litchi Mission Hub CSV format.

    Each row takes a photo (action 1) and sets the planned gimbal pitch.
    Altitude is relative to take-off (altitudemode=0), matching the mission
    contract. Litchi's cruise speed limit is capped at 15 m/s.
    """
    photos = payload.get("photo_points", [])
    headings = _leg_headings(payload)
    speed = min(float(payload.get("speed_ms", 8.0)), 15.0)
    altitude = float(payload.get("altitude_m", 0.0))
    gimbal_pitch = float(payload.get("gimbal_pitch_deg", -90.0))
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(LITCHI_COLUMNS)
    for point in photos:
        row = [""] * len(LITCHI_COLUMNS)
        values: dict[str, str | int | float] = {
            "latitude": f"{float(point['lat']):.8f}",
            "longitude": f"{float(point['lon']):.8f}",
            "altitude(m)": f"{altitude:.2f}",
            "heading(deg)": f"{headings.get(int(point['leg']), 0.0):.1f}",
            "curvesize(m)": "0.2",
            "rotationdir": 0,
            "gimbalmode": 2,
            "gimbalpitchangle": f"{gimbal_pitch:.1f}",
            "altitudemode": 0,
            "speed(m/s)": f"{speed:.2f}",
            "poi_latitude": "0",
            "poi_longitude": "0",
            "poi_altitude(m)": "0",
            "poi_altitudemode": 0,
            "photo_timeinterval": 0,
            "photo_distinterval": 0,
        }
        for index in range(1, 16):
            values[f"actiontype{index}"] = 1 if index == 1 else -1
            values[f"actionparam{index}"] = 0
        for column, value in values.items():
            row[LITCHI_COLUMNS.index(column)] = str(value)
        writer.writerow(row)
    return output.getvalue()


def export_mission(
    payload: Mapping[str, Any],
    fmt: str,
    *,
    lines: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[str, str, str]:
    """Return ``(content, media_type, extension)`` for json/kml/litchi_csv."""
    normalized = fmt.lower()
    if normalized == "json":
        return export_mission_json(payload), "application/json", "json"
    if normalized == "kml":
        return export_kml(payload, lines), "application/vnd.google-earth.kml+xml", "kml"
    if normalized in {"litchi_csv", "csv"}:
        return export_litchi_csv(payload), "text/csv", "csv"
    raise ValueError(f"Unsupported mission export format: {fmt}")
