"""Mission export and validation tests."""

from __future__ import annotations

import csv
import io
import json
import math
from xml.etree import ElementTree as ET

import pytest
from shapely.geometry import box, mapping

from agridrone.geo.crs import to_4326
from agridrone.mission.export import (
    LITCHI_COLUMNS,
    export_kml,
    export_litchi_csv,
    export_mission,
)
from agridrone.mission.grid import MissionParams, plan_grid
from agridrone.mission.types import compute_mission_sha256, validate_mission_payload


def _mission() -> tuple[object, dict[str, object]]:
    side = 180.0
    square = box(780_000.0, 4_940_000.0, 780_000.0 + side, 4_940_000.0 + side)
    parcel = mapping(to_4326(square, 32635))
    plan = plan_grid(parcel, MissionParams(altitude_m=80.0), parcel_id="parcel-1", name="Test parcel")
    payload = plan.signed_payload(mission_id="00000000-0000-0000-0000-000000000001")
    return plan, payload


def test_mission_hash_roundtrip_and_tamper_detection() -> None:
    _, payload = _mission()
    validate_mission_payload(payload)
    assert payload["sha256"] == compute_mission_sha256(payload)
    tampered = dict(payload)
    tampered["altitude_m"] = 95.0
    with pytest.raises(ValueError, match="sha256"):
        validate_mission_payload(tampered)
    wrong_version = dict(payload)
    wrong_version["format_version"] = 2
    with pytest.raises(ValueError, match="format_version"):
        validate_mission_payload(wrong_version)


def test_kml_export_is_valid_and_contains_lines_and_points() -> None:
    plan, payload = _mission()
    kml = export_kml(payload, [line.to_dict() for line in plan.lines])
    root = ET.fromstring(kml)
    assert root.tag.endswith("kml")
    namespace = {"k": "http://www.opengis.net/kml/2.2"}
    line_strings = root.findall(".//k:LineString", namespace)
    points = root.findall(".//k:Point", namespace)
    assert len(line_strings) == len(plan.legs)
    assert len(points) >= len(payload["photo_points"])
    coordinates = line_strings[0].find("k:coordinates", namespace)
    assert coordinates is not None and coordinates.text
    assert "," in coordinates.text
    content, mime, ext = export_mission(payload, "kml", lines=[line.to_dict() for line in plan.lines])
    assert ext == "kml" and "kml" in mime and content == kml


def test_litchi_csv_header_rows_and_actions() -> None:
    _, payload = _mission()
    text = export_litchi_csv(payload)
    rows = list(csv.reader(io.StringIO(text)))
    assert tuple(rows[0]) == LITCHI_COLUMNS
    assert len(LITCHI_COLUMNS) == 46
    assert len(rows) == len(payload["photo_points"]) + 1
    assert all(len(row) == len(LITCHI_COLUMNS) for row in rows)
    first = dict(zip(LITCHI_COLUMNS, rows[1], strict=True))
    assert first["actiontype1"] == "1"  # take photo
    assert first["actionparam1"] == "0"
    assert first["gimbalmode"] == "2"
    assert first["gimbalpitchangle"] == "-90.0"
    assert first["altitudemode"] == "0"
    assert first["speed(m/s)"] == "6.00"
    assert first["altitude(m)"] == "80.00"
    assert first["photo_timeinterval"] == "0"
    with pytest.raises(ValueError):
        export_mission(payload, "geojson")


def test_export_json_is_parseable_and_matches_hash() -> None:
    _, payload = _mission()
    content, mime, ext = export_mission(payload, "json")
    assert mime == "application/json" and ext == "json"
    decoded = json.loads(content)
    validate_mission_payload(decoded)
    assert decoded["sha256"] == payload["sha256"]
    assert math.isfinite(decoded["estimates"]["duration_min"])
