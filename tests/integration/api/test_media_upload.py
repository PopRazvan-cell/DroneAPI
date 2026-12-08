"""Integration tests for signed files, tusd hooks and folder ingestion."""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from uuid import UUID, uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pyproj import Transformer

from agridrone.core.config import Settings
from agridrone.ingest.cli import _ingest_folder
from agridrone.mock.photos import generate_photos
from agridrone.mock.synthetic.scene import generate_scene
from agridrone.storage.filestore import LocalFileStore


def _square(half_m: float = 1000.0) -> dict[str, object]:
    to_utm = Transformer.from_crs(4326, 32635, always_xy=True)
    to_wgs = Transformer.from_crs(32635, 4326, always_xy=True)
    cx, cy = to_utm.transform(27.10, 44.55)
    corners = [
        (cx - half_m, cy - half_m),
        (cx + half_m, cy - half_m),
        (cx + half_m, cy + half_m),
        (cx - half_m, cy + half_m),
        (cx - half_m, cy - half_m),
    ]
    return {"type": "Polygon", "coordinates": [[to_wgs.transform(x, y) for x, y in corners]]}


@pytest.fixture
def settings(test_settings: Settings) -> Settings:
    """Use the real test database, not the unit-test settings fixture."""
    return test_settings


@pytest.fixture(scope="module")
def mock_photo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    scene = generate_scene("tiny", 31, tmp_path_factory.mktemp("scene"), overwrite=True)
    photos = generate_photos(scene.out_dir, max_photos=1)
    return next(photos.out_dir.glob("*.jpg"))


@pytest.fixture
def flight_id(client: TestClient, auth_headers: dict[str, str]) -> str:
    farm = client.post(
        "/api/v1/farms",
        headers=auth_headers,
        json={
            "name": f"Media farm {uuid4().hex[:8]}",
            "location": {"type": "Point", "coordinates": [27.10, 44.55]},
        },
    ).json()
    parcel = client.post(
        "/api/v1/parcels",
        headers=auth_headers,
        json={"farm_id": farm["id"], "name": "Media parcel", "geom": _square()},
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
    return str(created.json()["id"])


def _upload_token(client: TestClient, auth_headers: dict[str, str], flight_id: str) -> str:
    session = client.post(f"/api/v1/flights/{flight_id}/upload-session", headers=auth_headers)
    assert session.status_code == 200, session.text
    payload = session.json()
    assert payload["max_file_size"] > 0
    assert payload["tus_endpoint"].endswith("/files/")
    return str(payload["upload_token"])


def _hook_payload(
    hook_type: str,
    flight_id: str,
    token: str,
    filename: str,
    *,
    upload_id: str | None = None,
    size: int = 1234,
) -> dict[str, object]:
    upload: dict[str, object] = {
        "Size": size,
        "MetaData": {
            "filename": filename,
            "flight_id": flight_id,
            "upload_token": token,
        },
    }
    if upload_id is not None:
        upload["ID"] = upload_id
    return {"Type": hook_type, "Event": {"Upload": upload}}


def _copy_upload(settings: Settings, upload_id: str, source: Path) -> None:
    destination = settings.storage_dir / "_uploads" / upload_id
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)


def _post_finish(
    client: TestClient,
    settings: Settings,
    flight_id: str,
    token: str,
    upload_id: str,
    source: Path,
) -> dict[str, object]:
    _copy_upload(settings, upload_id, source)
    response = client.post(
        "/internal/tus-hooks",
        json=_hook_payload(
            "post-finish",
            flight_id,
            token,
            source.name,
            upload_id=upload_id,
            size=source.stat().st_size,
        ),
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_tus_pre_create_rejects_non_media_and_bad_token(
    client: TestClient, auth_headers: dict[str, str], flight_id: str
) -> None:
    token = _upload_token(client, auth_headers, flight_id)

    non_media = client.post(
        "/internal/tus-hooks",
        json=_hook_payload("pre-create", flight_id, token, "notes.txt"),
    )
    assert non_media.status_code == 200
    assert non_media.json()["HTTPResponse"]["StatusCode"] == 415
    assert non_media.json()["RejectUpload"] is True

    bad_token = client.post(
        "/internal/tus-hooks",
        json=_hook_payload("pre-create", flight_id, token + "tampered", "photo.jpg"),
    )
    assert bad_token.status_code == 200
    assert bad_token.json()["HTTPResponse"]["StatusCode"] == 403

    accepted = client.post(
        "/internal/tus-hooks",
        json=_hook_payload("pre-create", flight_id, token, "photo.jpg"),
    )
    assert accepted.status_code == 200
    assert accepted.json()["HTTPResponse"]["StatusCode"] == 200
    assert "RejectUpload" not in accepted.json()

    summary = client.get(f"/api/v1/flights/{flight_id}/capture-summary", headers=auth_headers)
    assert summary.status_code == 200, summary.text
    assert summary.json()["rejected_count"] == 1
    assert summary.json()["rejected_reasons"][0]["filename"] == "notes.txt"


def test_tus_finish_ingests_deduplicates_and_serves_signed_files(
    client: TestClient,
    settings: Settings,
    auth_headers: dict[str, str],
    flight_id: str,
    mock_photo: Path,
) -> None:
    token = _upload_token(client, auth_headers, flight_id)
    first_id = uuid4().hex
    first = _post_finish(client, settings, flight_id, token, first_id, mock_photo)
    assert first["HTTPResponse"]["StatusCode"] == 200

    listed = client.get(f"/api/v1/flights/{flight_id}/media", headers=auth_headers)
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 1
    media = listed.json()["items"][0]
    assert media["media_type"] == "photo"
    assert media["warnings"] is None or "missing_gps" not in media["warnings"]
    assert media["thumbnail_url"]
    assert media["file_url"].startswith("/api/v1/files/media/")
    assert media["thumbnail_url"].startswith("/api/v1/files/media/")

    fetched = client.get(f"/api/v1/media/{media['id']}", headers=auth_headers)
    assert fetched.status_code == 200
    assert fetched.json()["sha256"] == media["sha256"]

    bbox = (
        f"{media['longitude'] - 0.001:.6f},{media['latitude'] - 0.001:.6f},"
        f"{media['longitude'] + 0.001:.6f},{media['latitude'] + 0.001:.6f}"
    )
    filtered = client.get(
        f"/api/v1/flights/{flight_id}/media",
        headers=auth_headers,
        params={"type": "photo", "bbox": bbox},
    )
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    no_video = client.get(
        f"/api/v1/flights/{flight_id}/media", headers=auth_headers, params={"type": "video"}
    )
    assert no_video.json()["total"] == 0

    file_response = client.get(media["file_url"])
    assert file_response.status_code == 200, file_response.text
    assert file_response.headers["accept-ranges"] == "bytes"
    ranged = client.get(media["file_url"], headers={"Range": "bytes=0-15"})
    assert ranged.status_code == 206
    assert len(ranged.content) == 16
    assert ranged.headers["content-range"].startswith("bytes 0-15/")

    thumbnail = client.get(media["thumbnail_url"])
    assert thumbnail.status_code == 200

    if_none_match = client.get(media["file_url"], headers={"If-None-Match": file_response.headers["etag"]})
    assert if_none_match.status_code == 304

    summary = client.get(f"/api/v1/flights/{flight_id}/capture-summary", headers=auth_headers)
    assert summary.status_code == 200, summary.text
    assert summary.json()["photo_count"] == 1
    assert summary.json()["gps_count"] == 1
    assert summary.json()["coverage_pct"] >= 0

    duplicate_id = uuid4().hex
    duplicate = _post_finish(client, settings, flight_id, token, duplicate_id, mock_photo)
    assert duplicate["HTTPResponse"]["StatusCode"] == 200
    listed_again = client.get(f"/api/v1/flights/{flight_id}/media", headers=auth_headers)
    assert listed_again.json()["total"] == 1


def test_no_gps_photo_is_accepted_with_warning(
    client: TestClient,
    settings: Settings,
    auth_headers: dict[str, str],
    flight_id: str,
) -> None:
    token = _upload_token(client, auth_headers, flight_id)
    # A textured image without EXIF exercises the no-GPS acceptance path.
    rng = np.random.default_rng(7)
    image = rng.integers(0, 255, (256, 256, 3), dtype=np.uint8)
    path = settings.storage_dir / "no_exif.jpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(image).save(path, quality=90)
    try:
        response = _post_finish(client, settings, flight_id, token, uuid4().hex, path)
    finally:
        path.unlink(missing_ok=True)
    assert response["HTTPResponse"]["StatusCode"] == 200

    listed = client.get(f"/api/v1/flights/{flight_id}/media", headers=auth_headers)
    item = listed.json()["items"][0]
    assert "missing_gps" in item["warnings"]
    assert item["thumbnail_url"]


def test_signed_file_url_expires_and_rejects_tampering(
    client: TestClient,
    settings: Settings,
    auth_headers: dict[str, str],
    flight_id: str,
    mock_photo: Path,
) -> None:
    token = _upload_token(client, auth_headers, flight_id)
    _post_finish(client, settings, flight_id, token, uuid4().hex, mock_photo)
    media = client.get(f"/api/v1/flights/{flight_id}/media", headers=auth_headers).json()["items"][0]

    store = LocalFileStore(settings.storage_dir, settings.secret_key.get_secret_value())
    key = next(key for key in store.list() if key.endswith(mock_photo.name))
    expired = store.signed_url(key, ttl_seconds=-1)
    assert client.get(expired).status_code == 403
    expired_media = store.signed_url(f"media/{media['id']}", ttl_seconds=-1)
    assert client.get(expired_media).status_code == 403

    tampered = media["file_url"].replace("sig=", "sig=0")
    assert client.get(tampered).status_code == 403

    traversal = client.get("/api/v1/files/%2E%2E/outside?exp=9999999999&sig=x")
    assert traversal.status_code == 403


def test_folder_ingest_is_idempotent(
    client: TestClient,
    settings: Settings,
    auth_headers: dict[str, str],
    flight_id: str,
    mock_photo: Path,
    tmp_path: Path,
) -> None:
    folder = tmp_path / "folder"
    folder.mkdir()
    shutil.copyfile(mock_photo, folder / mock_photo.name)
    (folder / "readme.txt").write_text("not media", encoding="utf-8")

    asyncio.run(_ingest_folder(folder, UUID(flight_id), settings))
    first = client.get(f"/api/v1/flights/{flight_id}/media", headers=auth_headers)
    assert first.status_code == 200
    assert first.json()["total"] == 1

    asyncio.run(_ingest_folder(folder, UUID(flight_id), settings))
    second = client.get(f"/api/v1/flights/{flight_id}/media", headers=auth_headers)
    assert second.json()["total"] == 1
