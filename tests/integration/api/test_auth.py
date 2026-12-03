"""Dev auth and problem+json tests."""

from __future__ import annotations

from fastapi.testclient import TestClient

from agridrone.api.main import create_app
from agridrone.core.config import Settings


def test_missing_token_is_problem_json(client: TestClient) -> None:
    response = client.get("/api/v1/farms")
    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.headers["www-authenticate"] == "Bearer"


def test_wrong_token_is_rejected(client: TestClient) -> None:
    response = client.get("/api/v1/farms", headers={"Authorization": "Bearer not-the-dev-token"})
    assert response.status_code == 401


def test_dev_token_is_refused_in_prod(test_database: object, tmp_path: object) -> None:
    from pathlib import Path

    settings = Settings(
        _env_file=None,
        env="prod",
        database_url_override=test_database.url,
        data_dir=Path(str(tmp_path)) / "data",
        storage_dir=Path(str(tmp_path)) / "data" / "store",
    )
    app = create_app(settings)
    with TestClient(app) as test_client:
        response = test_client.get("/api/v1/farms", headers={"Authorization": "Bearer dev-token"})
    assert response.status_code == 401
