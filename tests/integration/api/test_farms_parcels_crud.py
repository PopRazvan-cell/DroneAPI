"""Farm and parcel CRUD, paging and problem+json tests."""

from __future__ import annotations

from uuid import uuid4

from fastapi.testclient import TestClient
from pyproj import Transformer


def _square_geojson(width_m: float = 100.0, height_m: float = 100.0) -> dict[str, object]:
    to_utm = Transformer.from_crs(4326, 32635, always_xy=True)
    to_wgs = Transformer.from_crs(32635, 4326, always_xy=True)
    cx, cy = to_utm.transform(27.10, 44.55)
    corners = [
        (cx - width_m / 2, cy - height_m / 2),
        (cx + width_m / 2, cy - height_m / 2),
        (cx + width_m / 2, cy + height_m / 2),
        (cx - width_m / 2, cy + height_m / 2),
        (cx - width_m / 2, cy - height_m / 2),
    ]
    return {
        "type": "Polygon",
        "coordinates": [[to_wgs.transform(x, y) for x, y in corners]],
    }


def _create_farm(client: TestClient, headers: dict[str, str]) -> dict[str, object]:
    response = client.post(
        "/api/v1/farms",
        headers=headers,
        json={
            "name": f"Farm {uuid4().hex[:8]}",
            "location": {"type": "Point", "coordinates": [27.10, 44.55]},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_farm_crud_and_paging(client: TestClient, auth_headers: dict[str, str]) -> None:
    farm = _create_farm(client, auth_headers)
    farm_id = farm["id"]

    listed = client.get("/api/v1/farms", headers=auth_headers)
    assert listed.status_code == 200
    body = listed.json()
    assert body["total"] >= 1
    assert any(item["id"] == farm_id for item in body["items"])

    fetched = client.get(f"/api/v1/farms/{farm_id}", headers=auth_headers)
    assert fetched.status_code == 200
    assert fetched.json()["name"] == farm["name"]

    patched = client.patch(
        f"/api/v1/farms/{farm_id}",
        headers=auth_headers,
        json={"name": "Ferma redenumită"},
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "Ferma redenumită"

    deleted = client.delete(f"/api/v1/farms/{farm_id}", headers=auth_headers)
    assert deleted.status_code == 204

    missing = client.get(f"/api/v1/farms/{farm_id}", headers=auth_headers)
    assert missing.status_code == 404
    assert missing.headers["content-type"].startswith("application/problem+json")


def test_parcel_crud_and_bbox(client: TestClient, auth_headers: dict[str, str]) -> None:
    farm = _create_farm(client, auth_headers)
    created = client.post(
        "/api/v1/parcels",
        headers=auth_headers,
        json={
            "farm_id": farm["id"],
            "name": "Parcela 100x100",
            "geom": _square_geojson(),
            "apia_code": "AG-TEST",
        },
    )
    assert created.status_code == 201, created.text
    parcel = created.json()
    assert parcel["area_ha"] == 1.0 or abs(parcel["area_ha"] - 1.0) < 0.01

    listed = client.get(
        f"/api/v1/parcels?farm_id={farm['id']}",
        headers=auth_headers,
    )
    assert listed.status_code == 200
    assert listed.json()["total"] == 1

    bbox = "27.09,44.54,27.11,44.56"
    bbox_listed = client.get(f"/api/v1/parcels?bbox={bbox}", headers=auth_headers)
    assert bbox_listed.status_code == 200
    assert bbox_listed.json()["total"] >= 1

    patched = client.patch(
        f"/api/v1/parcels/{parcel['id']}",
        headers=auth_headers,
        json={"name": "Parcela modificată"},
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "Parcela modificată"

    deleted = client.delete(f"/api/v1/parcels/{parcel['id']}", headers=auth_headers)
    assert deleted.status_code == 204
    missing = client.get(f"/api/v1/parcels/{parcel['id']}", headers=auth_headers)
    assert missing.status_code == 404


def test_invalid_farm_payload_returns_problem_json(client: TestClient, auth_headers: dict[str, str]) -> None:
    response = client.post(
        "/api/v1/farms",
        headers=auth_headers,
        json={"name": "bad", "location": {"type": "Point", "coordinates": [27.1]}},
    )
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["status"] == 422
