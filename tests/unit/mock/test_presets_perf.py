"""Performance gate for the water preset."""

from __future__ import annotations

import time
from pathlib import Path

from agridrone.mock.synthetic.scene import generate_scene


def test_water_preset_under_60_seconds(tmp_path: Path) -> None:
    started = time.perf_counter()
    result = generate_scene("water", 42, tmp_path / "water", overwrite=True)
    elapsed = time.perf_counter() - started

    assert elapsed < 60.0, f"water preset took {elapsed:.1f}s"
    assert result.metrics["water_pct"] > 0.0
    for key in ("orthophoto", "dsm", "dsm_dry", "truth_mask", "parcel", "preview", "scene"):
        assert result.files[key].is_file()
