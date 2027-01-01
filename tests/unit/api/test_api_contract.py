"""API surface tests that do not need a database or network access."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import agridrone.api.v1.health as health_module
from agridrone.api.main import create_app
from agridrone.core.config import Settings

EXPECTED_ROUTES = {
    "/api/v1/healthz": {"get"},
    "/api/v1/meta/classes": {"get"},
    "/api/v1/farms": {"get", "post"},
    "/api/v1/farms/{farm_id}": {"get", "patch", "delete"},
    "/api/v1/parcels": {"get", "post"},
    "/api/v1/parcels/import": {"post"},
    "/api/v1/parcels/{parcel_id}": {"get", "patch", "delete"},
    "/api/v1/parcels/{parcel_id}/crops": {"get", "post"},
    "/api/v1/flights": {"get", "post"},
    "/api/v1/flights/{flight_id}": {"get"},
    "/api/v1/missions": {"get", "post"},
    "/api/v1/missions/plan": {"post"},
    "/api/v1/missions/{mission_id}": {"get", "patch", "delete"},
    "/api/v1/missions/{mission_id}/export": {"get"},
    "/api/v1/missions/{mission_id}/runs": {"get", "post"},
    "/api/v1/mission-runs/{run_id}": {"get", "patch"},
    "/api/v1/mission-runs/{run_id}/events": {"post"},
    "/api/v1/farms/{farm_id}/summary": {"get"},
    "/api/v1/farms/{farm_id}/weather": {"get"},
    "/api/v1/parcels/{parcel_id}/timeline": {"get"},
    "/api/v1/parcels/{parcel_id}/stats": {"get"},
    "/api/v1/parcels/{parcel_id}/compare": {"get"},
    "/api/v1/parcels/{parcel_id}/risk-map": {"post"},
    "/api/v1/analyses/{analysis_id}/detections.geojson": {"get"},
    "/api/v1/analyses/{analysis_id}/export": {"get"},
    "/api/v1/orthomosaics/{orthomosaic_id}/tilejson": {"get"},
    "/api/v1/orthomosaics/{orthomosaic_id}/tiles/{z}/{x}/{y}.png": {"get"},
    "/api/v1/risk-maps/{risk_map_id}/tilejson": {"get"},
    "/api/v1/risk-maps/{risk_map_id}/tiles/{z}/{x}/{y}.png": {"get"},
    "/api/v1/reports": {"post"},
    "/api/v1/media/{media_id}/stream.m3u8": {"get"},
}


def test_openapi_documents_the_core_routes(settings: Settings) -> None:
    schema = create_app(settings).openapi()

    assert schema["info"]["title"] == "AgriDrone API"
    for path, methods in EXPECTED_ROUTES.items():
        assert path in schema["paths"], path
        assert methods <= set(schema["paths"][path]), path


def test_meta_classes_returns_contract_codes(settings: Settings) -> None:
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/v1/meta/classes")

    assert response.status_code == 200
    body = response.json()
    assert [item["code"] for item in body] == [0, 1, 2, 3, 4, 5, 6, 7, 255]
    assert body[3] == {"code": 3, "class_name": "water", "color": "#1E88E5"}


def test_unknown_route_is_problem_json(settings: Settings) -> None:
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/v1/definitely-not-a-route")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["title"] == "Not Found"
    assert body["status"] == 404
    assert body["detail"] == "Not Found"
    assert body["instance"].endswith("/api/v1/definitely-not-a-route")


def test_missing_bearer_token_is_problem_json(settings: Settings) -> None:
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/v1/farms")

    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.headers["www-authenticate"] == "Bearer"
    body = response.json()
    assert body["type"] == "https://agridrone.dev/problems/unauthorized"
    assert body["title"] == "Unauthorized"
    assert body["status"] == 401


async def _ok(_: Settings) -> str:
    return "ok"


def test_healthz_reports_degraded_storage(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health_module, "_check_db", _ok)
    monkeypatch.setattr(health_module, "_check_redis", _ok)
    monkeypatch.setattr(health_module, "_check_storage", lambda _: "unavailable")

    with TestClient(create_app(settings)) as client:
        response = client.get("/api/v1/healthz")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["db"] == "ok"
    assert body["redis"] == "ok"
    assert body["storage"] == "unavailable"
    assert body["version"]


def test_check_storage_rejects_a_regular_file(settings: Settings) -> None:
    blocked = settings.storage_dir
    blocked.parent.mkdir(parents=True, exist_ok=True)
    blocked.write_text("not a directory", encoding="utf-8")

    assert health_module._check_storage(settings) == "unavailable"
