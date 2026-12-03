"""Known-area test: a 100 x 100 m parcel is 1.00 ha."""

from __future__ import annotations

from uuid import uuid4

from fastapi.testclient import TestClient
from pyproj import Transformer


def test_parcel_area_100x100m(client: TestClient, auth_headers: dict[str, str]) -> None:
    to_utm = Transformer.from_crs(4326, 32635, always_xy=True)
    to_wgs = Transformer.from_crs(32635, 4326, always_xy=True)
    cx, cy = to_utm.transform(27.10, 44.55)
    half = 50.0
    corners = [
        (cx - half, cy - half),
        (cx + half, cy - half),
        (cx + half, cy + half),
        (cx - half, cy + half),
        (cx - half, cy - half),
    ]
    geometry = {
        "type": "Polygon",
        "coordinates": [[to_wgs.transform(x, y) for x, y in corners]],
    }
    farm = client.post(
        "/api/v1/farms",
        headers=auth_headers,
        json={
            "name": f"Area farm {uuid4().hex[:8]}",
            "location": {"type": "Point", "coordinates": [27.10, 44.55]},
        },
    ).json()
    response = client.post(
        "/api/v1/parcels",
        headers=auth_headers,
        json={"farm_id": farm["id"], "name": "1 ha", "geom": geometry},
    )
    assert response.status_code == 201, response.text
    assert abs(response.json()["area_ha"] - 1.0) < 0.01
