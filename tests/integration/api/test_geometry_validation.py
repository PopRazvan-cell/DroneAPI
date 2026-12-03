"""API geometry validation tests."""

from __future__ import annotations

from uuid import uuid4

from fastapi.testclient import TestClient
from pyproj import Transformer


def _square(width_m: float) -> dict[str, object]:
    to_utm = Transformer.from_crs(4326, 32635, always_xy=True)
    to_wgs = Transformer.from_crs(32635, 4326, always_xy=True)
    cx, cy = to_utm.transform(27.10, 44.55)
    half = width_m / 2
    corners = [
        (cx - half, cy - half),
        (cx + half, cy - half),
        (cx + half, cy + half),
        (cx - half, cy + half),
        (cx - half, cy - half),
    ]
    return {"type": "Polygon", "coordinates": [[to_wgs.transform(x, y) for x, y in corners]]}


def _farm(client: TestClient, headers: dict[str, str]) -> dict[str, object]:
    response = client.post(
        "/api/v1/farms",
        headers=headers,
        json={
            "name": f"Geom farm {uuid4().hex[:8]}",
            "location": {"type": "Point", "coordinates": [27.10, 44.55]},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_parcel_too_large_is_rejected(client: TestClient, auth_headers: dict[str, str]) -> None:
    farm = _farm(client, auth_headers)
    response = client.post(
        "/api/v1/parcels",
        headers=auth_headers,
        json={"farm_id": farm["id"], "name": "too large", "geom": _square(5000)},
    )
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    assert "exceeds" in response.json()["detail"]


def test_parcel_outside_romania_is_rejected(client: TestClient, auth_headers: dict[str, str]) -> None:
    farm = _farm(client, auth_headers)
    outside = {
        "type": "Polygon",
        "coordinates": [
            [
                [10.0, 50.0],
                [10.001, 50.0],
                [10.001, 50.001],
                [10.0, 50.001],
                [10.0, 50.0],
            ]
        ],
    }
    response = client.post(
        "/api/v1/parcels",
        headers=auth_headers,
        json={"farm_id": farm["id"], "name": "outside", "geom": outside},
    )
    assert response.status_code == 422
    assert "outside Romania" in response.json()["detail"]


def test_bowtie_is_repaired(client: TestClient, auth_headers: dict[str, str]) -> None:
    farm = _farm(client, auth_headers)
    bowtie = {
        "type": "Polygon",
        "coordinates": [
            [
                [27.098, 44.549],
                [27.101, 44.551],
                [27.098, 44.551],
                [27.101, 44.549],
                [27.098, 44.549],
            ]
        ],
    }
    response = client.post(
        "/api/v1/parcels",
        headers=auth_headers,
        json={"farm_id": farm["id"], "name": "bowtie", "geom": bowtie},
    )
    assert response.status_code == 201, response.text
    assert response.json()["area_ha"] > 0
