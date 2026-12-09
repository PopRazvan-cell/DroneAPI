"""Live NodeODM photogrammetry E2E test (opt-in).

This test is intentionally skipped in CI unless a real NodeODM and an image
folder are provided. Test Manager runs it with the public Brighton Beach set.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from rio_cogeo.cogeo import cog_validate

from agridrone.photogrammetry.nodeodm import NodeOdmEngine
from agridrone.photogrammetry.types import OdmOptions

NODEODM_URL = os.environ.get("AGRIDRONE_E2E_NODEODM_URL", "").rstrip("/")
IMAGES_DIR = (
    Path(os.environ.get("AGRIDRONE_E2E_ODM_IMAGES", ""))
    if os.environ.get("AGRIDRONE_E2E_ODM_IMAGES")
    else None
)
TIMEOUT_S = 900

pytestmark = pytest.mark.skipif(
    not NODEODM_URL or IMAGES_DIR is None,
    reason="set AGRIDRONE_E2E_NODEODM_URL and AGRIDRONE_E2E_ODM_IMAGES for the live NodeODM test",
)


def _default_gateway() -> str | None:
    try:
        for line in Path("/proc/net/route").read_text().splitlines()[1:]:
            fields = line.split()
            if len(fields) >= 3 and fields[1] == "00000000":
                raw = int(fields[2], 16)
                return ".".join(str((raw >> shift) & 0xFF) for shift in (0, 8, 16, 24))
    except OSError:
        return None
    return None


def _reachable_node_url() -> str:
    candidates = [NODEODM_URL]
    gateway = _default_gateway()
    if gateway:
        candidates.append(f"http://{gateway}:7104")
    candidates.extend(
        [
            "http://172.17.0.1:7104",
            "http://172.18.0.1:7104",
            "http://172.19.0.1:7104",
        ]
    )
    for candidate in dict.fromkeys(candidates):
        try:
            response = httpx.get(f"{candidate}/info", timeout=5)
        except httpx.HTTPError:
            continue
        if response.status_code == 200:
            return candidate
    pytest.fail(f"No reachable NodeODM found; tried {candidates}")


def test_real_nodeodm_produces_cogs() -> None:
    assert IMAGES_DIR is not None
    images = sorted(IMAGES_DIR.glob("*.JPG")) + sorted(IMAGES_DIR.glob("*.jpg"))
    assert len(images) >= 3, f"Need at least 3 ODM images in {IMAGES_DIR}"
    node_url = _reachable_node_url()
    out_dir = Path(os.environ.get("AGRIDRONE_E2E_ODM_OUT", "/tmp/agridrone-odm-e2e"))
    out_dir.mkdir(parents=True, exist_ok=True)
    engine = NodeOdmEngine(node_url)
    started = time.monotonic()
    events: list[dict[str, object]] = []
    engine.progress_callback = events.append
    result = engine.process(
        uuid4(),
        images,
        None,
        OdmOptions(
            fast_orthophoto=True,
            orthophoto_resolution_cm=10,
            feature_quality="medium",
            pc_quality="low",
            timeout_s=TIMEOUT_S,
        ),
        out_dir,
    )
    elapsed = time.monotonic() - started
    assert result.ortho_path.is_file()
    assert result.dsm_path is not None and result.dsm_path.is_file()
    assert result.footprint is not None
    assert cog_validate(result.ortho_path)[0]
    assert cog_validate(result.dsm_path)[0]
    assert result.report["engine"] == "nodeodm"
    assert result.report["photos_used"] == len(images)
    assert any(event.get("stage") == "completed" for event in events)
    assert elapsed < TIMEOUT_S
