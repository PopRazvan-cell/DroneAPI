"""Live end-to-end test: real tusd upload followed by the media API.

The test is opt-in because it writes data in a running environment and needs a
reachable tusd. Test Manager supplies the three ``AGRIDRONE_E2E_*`` variables;
plain pytest runs skip it otherwise.
"""

from __future__ import annotations

import base64
import io
import os
import time
from pathlib import Path
from urllib.parse import urljoin
from uuid import uuid4

import httpx
import pytest
from PIL import Image

API_URL = os.environ.get("AGRIDRONE_E2E_API_URL", "").rstrip("/")
DEV_TOKEN = os.environ.get("AGRIDRONE_E2E_DEV_TOKEN", "")
TUS_URL = os.environ.get("AGRIDRONE_E2E_TUS_URL", "").rstrip("/")
TIMEOUT_S = 30.0

pytestmark = pytest.mark.skipif(
    not API_URL or not DEV_TOKEN,
    reason="set AGRIDRONE_E2E_API_URL and AGRIDRONE_E2E_DEV_TOKEN for the live tus test",
)


def _default_gateway() -> str | None:
    """Best-effort Docker bridge gateway, where the host publishes tusd."""
    try:
        for line in Path("/proc/net/route").read_text().splitlines()[1:]:
            fields = line.split()
            if len(fields) >= 3 and fields[1] == "00000000":
                gateway = int(fields[2], 16)
                return ".".join(str((gateway >> shift) & 0xFF) for shift in (0, 8, 16, 24))
    except OSError:
        return None
    return None


def _tus_endpoint(client: httpx.Client, advertised: str) -> str:
    candidates = [TUS_URL, advertised]
    gateway = _default_gateway()
    if gateway:
        candidates.append(f"http://{gateway}:7101/files/")
    candidates.extend(
        [
            "http://172.17.0.1:7101/files/",
            "http://172.18.0.1:7101/files/",
            "http://172.19.0.1:7101/files/",
        ]
    )
    seen: set[str] = set()
    for candidate in candidates:
        candidate = candidate.rstrip("/") + "/"
        if candidate in seen:
            continue
        seen.add(candidate)
        try:
            response = client.options(
                candidate,
                headers={"Tus-Resumable": "1.0.0"},
                timeout=5,
            )
        except httpx.HTTPError:
            continue
        if response.status_code in {200, 204}:
            return candidate
    pytest.fail("No reachable tusd endpoint; set AGRIDRONE_E2E_TUS_URL")


def _tus_upload(
    client: httpx.Client,
    endpoint: str,
    payload: bytes,
    filename: str,
    flight_id: str,
    upload_token: str,
) -> None:
    metadata = ",".join(
        f"{name} {base64.b64encode(value.encode()).decode()}"
        for name, value in {
            "filename": filename,
            "flight_id": flight_id,
            "upload_token": upload_token,
        }.items()
    )
    created = client.post(
        endpoint,
        headers={
            "Tus-Resumable": "1.0.0",
            "Upload-Length": str(len(payload)),
            "Upload-Metadata": metadata,
        },
        timeout=TIMEOUT_S,
    )
    assert created.status_code == 201, created.text
    location = urljoin(endpoint, created.headers["location"])
    finished = client.patch(
        location,
        headers={
            "Tus-Resumable": "1.0.0",
            "Upload-Offset": "0",
            "Content-Type": "application/offset+octet-stream",
        },
        content=payload,
        timeout=TIMEOUT_S,
    )
    assert finished.status_code == 204, finished.text


def _jpeg_bytes() -> bytes:
    image = Image.effect_noise((640, 480), 72).convert("RGB")
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


def test_real_tus_upload_appears_in_flight_media() -> None:
    assert API_URL
    suffix = uuid4().hex[:10]
    geometry = {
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
    }
    auth = {"Authorization": f"Bearer {DEV_TOKEN}"}
    farm_id: str | None = None
    with httpx.Client(headers=auth, timeout=TIMEOUT_S) as api, httpx.Client(timeout=TIMEOUT_S) as bare:
        try:
            farm = api.post(
                f"{API_URL}/api/v1/farms",
                json={
                    "name": f"[TEST QA] tus e2e {suffix}",
                    "location": {"type": "Point", "coordinates": [27.1, 44.55]},
                    "notes": "Creată de testul E2E tus [TEST QA]",
                },
            )
            farm.raise_for_status()
            farm_id = farm.json()["id"]

            parcel = api.post(
                f"{API_URL}/api/v1/parcels",
                json={
                    "farm_id": farm_id,
                    "name": f"[TEST QA] parcelă tus {suffix}",
                    "geom": geometry,
                },
            )
            parcel.raise_for_status()

            flight = api.post(
                f"{API_URL}/api/v1/flights",
                json={
                    "parcel_id": parcel.json()["id"],
                    "flown_at": "2026-05-20T09:00:00Z",
                    "type": "post_rain",
                    "altitude_m": 80,
                    "notes": "Zbor creat de testul E2E tus [TEST QA]",
                },
            )
            flight.raise_for_status()
            flight_id = flight.json()["id"]

            session = api.post(f"{API_URL}/api/v1/flights/{flight_id}/upload-session")
            session.raise_for_status()
            session_body = session.json()
            endpoint = _tus_endpoint(bare, session_body["tus_endpoint"])

            filename = f"tus_e2e_{suffix}.jpg"
            payload = _jpeg_bytes()
            _tus_upload(
                bare,
                endpoint,
                payload,
                filename,
                flight_id,
                session_body["upload_token"],
            )

            deadline = time.monotonic() + TIMEOUT_S
            media: dict[str, object] = {}
            while time.monotonic() < deadline:
                listed = api.get(f"{API_URL}/api/v1/flights/{flight_id}/media")
                listed.raise_for_status()
                body = listed.json()
                if body["total"] == 1:
                    media = body["items"][0]
                    break
                time.sleep(0.5)
            assert media, "uploaded media did not appear in GET /flights/{id}/media"
            assert media["filename"] == filename
            assert media["media_type"] == "photo"
            assert media["size_bytes"] == len(payload)

            file_response = bare.get(f"{API_URL}{media['file_url']}")
            assert file_response.status_code == 200
            assert file_response.content == payload
            thumbnail_response = bare.get(f"{API_URL}{media['thumbnail_url']}")
            assert thumbnail_response.status_code == 200
        finally:
            if farm_id is not None:
                api.delete(f"{API_URL}/api/v1/farms/{farm_id}")
