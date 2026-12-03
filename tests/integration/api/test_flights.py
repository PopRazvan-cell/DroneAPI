"""Flight endpoint tests."""

from __future__ import annotations

from uuid import uuid4

from fastapi.testclient import TestClient
from pyproj import Transformer


def _square() -> dict[str, object]:
    to_utm = Transformer.from_crs(4326, 32635, always_xy=True)
    to_wgs = Transformer.from_crs(32635, 4326, always_xy=True)
    cx, cy = to_utm.transform(27.10, 44.55)
    corners = [
        (cx - 50, cy - 50),
        (cx + 50, cy - 50),
        (cx + 50, cy + 50),
        (cx - 50, cy + 50),
        (cx - 50, cy - 50),
    ]
    return {"type": "Polygon", "coordinates": [[to_wgs.transform(x, y) for x, y in corners]]}


def test_flight_create_list_get(client: TestClient, auth_headers: dict[str, str]) -> None:
    farm = client.post(
        "/api/v1/farms",
        headers=auth_headers,
        json={
            "name": f"Flight farm {uuid4().hex[:8]}",
            "location": {"type": "Point", "coordinates": [27.10, 44.55]},
        },
    ).json()
    parcel = client.post(
        "/api/v1/parcels",
        headers=auth_headers,
        json={"farm_id": farm["id"], "name": "Flight parcel", "geom": _square()},
    ).json()

    created = client.post(
        "/api/v1/flights",
        headers=auth_headers,
        json={
            "parcel_id": parcel["id"],
            "flown_at": "2026-05-20T09:00:00Z",
            "type": "post_rain",
            "altitude_m": 80,
        },
    )
    assert created.status_code == 201, created.text
    flight = created.json()
    assert flight["type"] == "post_rain"

    listed = client.get(
        f"/api/v1/flights?parcel_id={parcel['id']}&type=post_rain",
        headers=auth_headers,
    )
    assert listed.status_code == 200
    assert listed.json()["total"] == 1

    fetched = client.get(f"/api/v1/flights/{flight['id']}", headers=auth_headers)
    assert fetched.status_code == 200
    assert fetched.json()["id"] == flight["id"]
