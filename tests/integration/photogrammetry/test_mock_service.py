"""Integration test for the MockEngine persistence path (real MySQL + storage)."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import select

from agridrone.core.config import Settings
from agridrone.db.models import Flight, Orthomosaic
from agridrone.db.session import session_scope
from agridrone.mock.synthetic.scene import generate_scene
from agridrone.photogrammetry.service import process_flight
from agridrone.storage.filestore import LocalFileStore


def _create_flight(client: TestClient, auth_headers: dict[str, str], notes: str) -> tuple[str, str, str]:
    suffix = notes[-12:].replace("/", "_")
    farm = client.post(
        "/api/v1/farms",
        headers=auth_headers,
        json={
            "name": f"[TEST QA] photo farm {suffix}",
            "location": {"type": "Point", "coordinates": [27.10, 44.55]},
        },
    ).json()
    parcel = client.post(
        "/api/v1/parcels",
        headers=auth_headers,
        json={
            "farm_id": farm["id"],
            "name": "[TEST QA] photo parcel",
            "geom": {
                "type": "Polygon",
                "coordinates": [
                    [
                        [27.098, 44.548],
                        [27.102, 44.548],
                        [27.102, 44.552],
                        [27.098, 44.552],
                        [27.098, 44.548],
                    ]
                ],
            },
        },
    ).json()
    flight = client.post(
        "/api/v1/flights",
        headers=auth_headers,
        json={
            "parcel_id": parcel["id"],
            "flown_at": "2026-05-20T09:00:00Z",
            "type": "post_rain",
            "altitude_m": 80,
            "notes": notes,
        },
    ).json()
    return farm["id"], parcel["id"], flight["id"]


async def test_mock_engine_persists_contract_keys(
    client: TestClient,
    auth_headers: dict[str, str],
    test_settings: Settings,
    tmp_path: Path,
) -> None:
    scene = generate_scene("tiny", 71, tmp_path / "scene", overwrite=True)
    _, _, flight_id = _create_flight(client, auth_headers, f"scene_dir={scene.out_dir}")
    settings = test_settings
    store = LocalFileStore(settings.storage_dir, settings.secret_key.get_secret_value())

    async with session_scope(settings) as session:
        row = await process_flight(session, store, settings, UUID(flight_id))

    assert row.status == "succeeded"
    assert row.ortho_key is not None and store.exists(row.ortho_key)
    assert row.dsm_key is not None and store.exists(row.dsm_key)
    assert row.ortho_key.endswith("/ortho/orthophoto.cog.tif")
    assert row.dsm_key.endswith("/ortho/dsm.cog.tif")
    assert row.gsd_cm is not None and row.gsd_cm > 0
    assert row.footprint is not None
    assert row.report is not None and row.report["engine"] == "mock"

    async with session_scope(settings) as session:
        flight = await session.get(Flight, UUID(flight_id))
        stored = await session.scalar(select(Orthomosaic).where(Orthomosaic.flight_id == UUID(flight_id)))
    assert flight is not None and flight.status == "succeeded"
    assert stored is not None and stored.status == "succeeded"


async def test_mock_missing_scene_is_failed_with_message(
    client: TestClient,
    auth_headers: dict[str, str],
    test_settings: Settings,
) -> None:
    _, _, flight_id = _create_flight(client, auth_headers, "scene_dir=/tmp/definitely-not-a-scene-agridrone")
    settings = test_settings
    store = LocalFileStore(settings.storage_dir, settings.secret_key.get_secret_value())

    async with session_scope(settings) as session:
        row = await process_flight(session, store, settings, UUID(flight_id))

    assert row.status == "failed"
    assert row.error_message is not None and "synthetic scene" in row.error_message.lower()
    async with session_scope(settings) as session:
        flight = await session.get(Flight, UUID(flight_id))
    assert flight is not None and flight.status == "failed"
