"""Step 14 + DroneApp mission API integration tests."""

from __future__ import annotations

import csv
import io
import json
from types import SimpleNamespace
from uuid import uuid4
from xml.etree import ElementTree as ET

from fastapi.testclient import TestClient
from pyproj import Transformer

from agridrone.api.deps import get_current_user
from agridrone.mission.types import validate_mission_payload


def _parcel_geojson(size_m: float = 300.0) -> dict[str, object]:
    to_utm = Transformer.from_crs(4326, 32635, always_xy=True)
    to_wgs = Transformer.from_crs(32635, 4326, always_xy=True)
    cx, cy = to_utm.transform(27.10, 44.55)
    corners = [
        (cx - size_m / 2, cy - size_m / 2),
        (cx + size_m / 2, cy - size_m / 2),
        (cx + size_m / 2, cy + size_m / 2),
        (cx - size_m / 2, cy + size_m / 2),
        (cx - size_m / 2, cy - size_m / 2),
    ]
    return {
        "type": "Polygon",
        "coordinates": [[to_wgs.transform(x, y) for x, y in corners]],
    }


def _create_parcel(client: TestClient, headers: dict[str, str]) -> str:
    farm = client.post(
        "/api/v1/farms",
        headers=headers,
        json={
            "name": f"Mission farm {uuid4().hex[:8]}",
            "location": {"type": "Point", "coordinates": [27.10, 44.55]},
        },
    )
    assert farm.status_code == 201, farm.text
    parcel = client.post(
        "/api/v1/parcels",
        headers=headers,
        json={"farm_id": farm.json()["id"], "name": "Mission parcel", "geom": _parcel_geojson()},
    )
    assert parcel.status_code == 201, parcel.text
    return str(parcel.json()["id"])


def test_plan_create_export_ready_flow(client: TestClient, auth_headers: dict[str, str]) -> None:
    parcel_id = _create_parcel(client, auth_headers)
    plan_body = {
        "parcel_id": parcel_id,
        "name": "Misiune test 80 m",
        "altitude_m": 80,
        "front_overlap": 0.70,
        "side_overlap": 0.75,
        "max_speed_ms": 6.0,
        "buffer_m": 5.0,
    }
    preview = client.post("/api/v1/missions/plan", headers=auth_headers, json=plan_body)
    assert preview.status_code == 200, preview.text
    preview_body = preview.json()
    assert preview_body["format_version"] == 1
    assert preview_body["photo_points"]
    assert preview_body["legs"]
    assert preview_body["battery_splits"]
    assert preview_body["geofence"]["type"] == "Polygon"
    assert preview_body["estimates"]["photos"] == len(preview_body["photo_points"])
    assert preview_body["gsd_cm"] == 2.748

    created = client.post("/api/v1/missions", headers=auth_headers, json=plan_body)
    assert created.status_code == 201, created.text
    mission = created.json()
    mission_id = mission["id"]
    assert mission["status"] == "draft"
    assert mission["sha256"]
    assert mission["photo_points"]

    detail = client.get(f"/api/v1/missions/{mission_id}", headers=auth_headers)
    assert detail.status_code == 200
    detail_body = detail.json()
    assert detail_body["id"] == mission_id
    assert detail_body["lines"]
    assert detail_body["photo_points"] == mission["photo_points"]

    app_payload = client.get(f"/api/v1/missions/{mission_id}?format=json", headers=auth_headers)
    assert app_payload.status_code == 200
    app_mission = app_payload.json()
    assert set(app_mission) == {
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
    validate_mission_payload(app_mission)
    assert app_mission["mission_id"] == mission_id

    patched = client.patch(f"/api/v1/missions/{mission_id}", headers=auth_headers, json={"status": "ready"})
    assert patched.status_code == 200, patched.text
    assert patched.json()["status"] == "ready"

    listed = client.get("/api/v1/missions?status=ready&parcel_id=" + parcel_id, headers=auth_headers)
    assert listed.status_code == 200
    listed_body = listed.json()
    assert listed_body["total"] == 1
    assert listed_body["items"][0]["id"] == mission_id

    for fmt in ("json", "kml", "litchi_csv"):
        exported = client.get(f"/api/v1/missions/{mission_id}/export?format={fmt}", headers=auth_headers)
        assert exported.status_code == 200, f"{fmt}: {exported.text}"
        assert "attachment" in exported.headers["content-disposition"]
        if fmt == "json":
            validate_mission_payload(json.loads(exported.text))
        elif fmt == "kml":
            root = ET.fromstring(exported.text)
            assert root.tag.endswith("kml")
            assert root.findall(".//{http://www.opengis.net/kml/2.2}LineString")
        else:
            rows = list(csv.reader(io.StringIO(exported.text)))
            assert len(rows[0]) == 46
            assert rows[0][0] == "latitude"
            assert len(rows) == len(app_mission["photo_points"]) + 1

    invalid = client.post(
        "/api/v1/missions/plan",
        headers=auth_headers,
        json={**plan_body, "altitude_m": 150},
    )
    assert invalid.status_code == 422
    assert invalid.headers["content-type"].startswith("application/problem+json")


def test_run_lifecycle_idempotent_events_and_resume(client: TestClient, auth_headers: dict[str, str]) -> None:
    parcel_id = _create_parcel(client, auth_headers)
    created = client.post(
        "/api/v1/missions",
        headers=auth_headers,
        json={
            "parcel_id": parcel_id,
            "name": "Run mission",
            "altitude_m": 80,
            "front_overlap": 0.70,
            "side_overlap": 0.75,
        },
    )
    assert created.status_code == 201, created.text
    mission = created.json()
    mission_id = mission["id"]
    total_photos = len(mission["photo_points"])
    client.patch(f"/api/v1/missions/{mission_id}", headers=auth_headers, json={"status": "ready"})

    started = client.post(
        f"/api/v1/missions/{mission_id}/runs",
        headers=auth_headers,
        json={"pilot": "pilot@test.local"},
    )
    assert started.status_code == 201, started.text
    run_id = started.json()["run_id"]
    flight_id = started.json()["flight_id"]
    assert started.json()["mission_id"] == mission_id
    assert started.json()["resume_from_index"] is None

    flight = client.get(f"/api/v1/flights/{flight_id}", headers=auth_headers)
    assert flight.status_code == 200
    assert flight.json()["parcel_id"] == parcel_id
    assert flight.json()["altitude_m"] == 80

    events = [
        {
            "event_id": str(uuid4()),
            "type": "photo_taken",
            "point_index": 0,
            "filename": "DJI_0001.JPG",
            "timestamp": "2026-12-29T10:00:02Z",
        },
        {
            "event_id": str(uuid4()),
            "type": "photo_taken",
            "point_index": 1,
            "filename": "DJI_0002.JPG",
            "timestamp": "2026-12-29T10:00:05Z",
        },
    ]
    batch = {"events": events}
    first = client.post(f"/api/v1/mission-runs/{run_id}/events", headers=auth_headers, json=batch)
    assert first.status_code == 200, first.text
    assert first.json() == {"accepted": 2, "duplicates": 0, "total": 2}
    second = client.post(f"/api/v1/mission-runs/{run_id}/events", headers=auth_headers, json=batch)
    assert second.status_code == 200
    assert second.json() == {"accepted": 0, "duplicates": 2, "total": 2}

    # Also accept a bare list body as a batch (DroneApp outbox convenience).
    extra = client.post(
        f"/api/v1/mission-runs/{run_id}/events",
        headers=auth_headers,
        json=[
            {
                "event_id": str(uuid4()),
                "event_type": "battery_swap_required",
                "index": 2,
            }
        ],
    )
    assert extra.status_code == 200, extra.text
    assert extra.json()["accepted"] == 1

    runs = client.get(f"/api/v1/missions/{mission_id}/runs", headers=auth_headers)
    assert runs.status_code == 200
    run_item = runs.json()["items"][0]
    assert run_item["id"] == run_id
    assert run_item["photos_taken"] == 2
    assert run_item["events_count"] == 3
    assert run_item["flight_id"] == flight_id

    partial = client.patch(
        f"/api/v1/mission-runs/{run_id}",
        headers=auth_headers,
        json={"status": "partial", "last_point_index": 1},
    )
    assert partial.status_code == 200, partial.text
    assert partial.json()["status"] == "partial"
    assert partial.json()["ended_at"] is not None
    assert (
        client.get(f"/api/v1/missions/{mission_id}", headers=auth_headers).json()["status"]
        == "partially_flown"
    )

    # A new run after a partial run exposes the resume index.
    second_run = client.post(f"/api/v1/missions/{mission_id}/runs", headers=auth_headers)
    assert second_run.status_code == 201
    assert second_run.json()["resume_from_index"] == 2
    second_run_id = second_run.json()["run_id"]
    completed = client.patch(
        f"/api/v1/mission-runs/{second_run_id}",
        headers=auth_headers,
        json={"status": "completed", "last_point_index": total_photos - 1},
    )
    assert completed.status_code == 200
    assert completed.json()["status"] == "completed"
    assert client.get(f"/api/v1/missions/{mission_id}", headers=auth_headers).json()["status"] == "flown"


def test_mission_org_isolation(
    client: TestClient,
    auth_headers: dict[str, str],
    test_database: object,
) -> None:
    parcel_id = _create_parcel(client, auth_headers)
    mission = client.post(
        "/api/v1/missions",
        headers=auth_headers,
        json={"parcel_id": parcel_id, "name": "Private mission", "altitude_m": 80},
    ).json()
    mission_id = mission["id"]
    run = client.post(f"/api/v1/missions/{mission_id}/runs", headers=auth_headers).json()
    run_id = run["run_id"]

    client.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        org_id=test_database.org_b_id,  # type: ignore[attr-defined]
        email="other@agridrone.local",
        role="admin",
    )
    try:
        for method, path, kwargs in (
            ("get", f"/api/v1/missions/{mission_id}", {}),
            ("get", f"/api/v1/missions/{mission_id}?format=json", {}),
            ("get", f"/api/v1/missions/{mission_id}/export?format=json", {}),
            ("get", f"/api/v1/missions/{mission_id}/runs", {}),
            ("post", f"/api/v1/missions/{mission_id}/runs", {}),
            ("patch", f"/api/v1/missions/{mission_id}", {"json": {"status": "ready"}}),
            ("get", f"/api/v1/mission-runs/{run_id}", {}),
            ("patch", f"/api/v1/mission-runs/{run_id}", {"json": {"status": "completed"}}),
            (
                "post",
                f"/api/v1/mission-runs/{run_id}/events",
                {"json": {"events": [{"event_id": str(uuid4()), "type": "photo_taken"}]}},
            ),
        ):
            response = getattr(client, method)(path, headers=auth_headers, **kwargs)
            assert response.status_code == 404, (method, path, response.text)
            assert response.headers["content-type"].startswith("application/problem+json")
        listed = client.get("/api/v1/missions", headers=auth_headers)
        assert listed.status_code == 200
        assert listed.json()["total"] == 0
    finally:
        client.app.dependency_overrides.pop(get_current_user, None)
