"""Season crop endpoint tests."""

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


def test_crop_create_list_and_conflict(client: TestClient, auth_headers: dict[str, str]) -> None:
    farm = client.post(
        "/api/v1/farms",
        headers=auth_headers,
        json={
            "name": f"Crop farm {uuid4().hex[:8]}",
            "location": {"type": "Point", "coordinates": [27.10, 44.55]},
        },
    ).json()
    parcel = client.post(
        "/api/v1/parcels",
        headers=auth_headers,
        json={"farm_id": farm["id"], "name": "Crop parcel", "geom": _square()},
    ).json()

    created = client.post(
        f"/api/v1/parcels/{parcel['id']}/crops",
        headers=auth_headers,
        json={"season": 2026, "crop": "corn", "row_spacing_m": 0.7},
    )
    assert created.status_code == 201, created.text
    assert created.json()["crop"] == "corn"

    duplicate = client.post(
        f"/api/v1/parcels/{parcel['id']}/crops",
        headers=auth_headers,
        json={"season": 2026, "crop": "wheat"},
    )
    assert duplicate.status_code == 409

    listed = client.get(f"/api/v1/parcels/{parcel['id']}/crops", headers=auth_headers)
    assert listed.status_code == 200
    assert len(listed.json()) == 1
