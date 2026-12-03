"""Organization isolation tests."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from agridrone.api.deps import get_current_user


def test_org_a_cannot_see_org_b_resources(
    client: TestClient,
    auth_headers: dict[str, str],
    test_database: object,
) -> None:
    created = client.post(
        "/api/v1/farms",
        headers=auth_headers,
        json={
            "name": "Org A farm",
            "location": {"type": "Point", "coordinates": [27.10, 44.55]},
        },
    )
    assert created.status_code == 201, created.text
    farm_id = created.json()["id"]

    client.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        org_id=test_database.org_b_id,
        email="other@agridrone.local",
        role="admin",
    )
    try:
        hidden = client.get(f"/api/v1/farms/{farm_id}", headers=auth_headers)
        assert hidden.status_code == 404
        listed = client.get("/api/v1/farms", headers=auth_headers)
        assert listed.status_code == 200
        assert listed.json()["total"] == 0
    finally:
        client.app.dependency_overrides.pop(get_current_user, None)
