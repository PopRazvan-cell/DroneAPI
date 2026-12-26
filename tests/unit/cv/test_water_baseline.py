"""Water baseline tests on small synthetic arrays and the tiny scene."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from rio_cogeo.cogeo import cog_validate
from shapely.geometry import shape

from agridrone.cv.common.base import AnalysisInput, AnalysisType
from agridrone.cv.eval import evaluate_masks, load_aligned_masks
from agridrone.cv.registry import get_analyzer
from agridrone.cv.water.baseline import discover_water
from agridrone.geo.crs import to_utm
from agridrone.mock.synthetic.scene import generate_scene


def _synthetic_rgb() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rgb = np.full((128, 128, 3), [123, 88, 60], dtype=np.float32)
    rgb += np.linspace(-4, 4, 128, dtype=np.float32)[None, :, None]
    water = np.zeros((128, 128), dtype=bool)
    water[32:96, 32:96] = True
    rgb[water] = [55, 80, 92]
    shadow = np.zeros((128, 128), dtype=bool)
    shadow[8:24, 80:120] = True
    rgb[shadow] = rgb[shadow] * 0.5
    vegetation = np.zeros((128, 128), dtype=bool)
    vegetation[96:120, 8:56] = True
    rgb[vegetation] = [58, 116, 48]
    return rgb.astype(np.uint8), water, shadow


def test_spectral_water_rejects_shadows() -> None:
    rgb, water, shadow = _synthetic_rgb()
    detection = discover_water(
        rgb,
        np.ones(water.shape, dtype=bool),
        pixel_size_m=0.05,
        params={
            "fill_hole_area_m2": 0.0,
            "open_radius_m": 0.0,
            "close_radius_m": 0.0,
            "max_local_std": 0.5,
        },
    )
    water_fraction = float((detection.water & water).sum() / water.sum())
    shadow_fraction = float((detection.water & shadow).sum() / shadow.sum())
    assert water_fraction > 0.95
    assert shadow_fraction < 0.20


def test_analyzer_writes_cog_and_stats_for_tiny_scene(tmp_path: Path) -> None:
    scene = generate_scene("tiny", 91, tmp_path / "scene", overwrite=True)
    assert "shadow_mask" in scene.files
    parcel_payload = json.loads(scene.files["parcel"].read_text(encoding="utf-8"))
    parcel_wgs = shape(parcel_payload["features"][0]["geometry"])
    analyzer = get_analyzer(AnalysisType.WATER)
    result = analyzer.run(
        AnalysisInput(
            ortho_path=scene.files["orthophoto"],
            parcel_geom_utm=to_utm(parcel_wgs),
            dsm_path=scene.files["dsm"],
            params={"write_debug": True},
        ),
        tmp_path / "out",
    )
    valid, errors, _ = cog_validate(result.mask_path)
    assert valid, errors
    for key in ("parcel_area_m2", "water_area_m2", "water_pct", "water_zones", "wet_soil_pct"):
        assert key in result.stats
        assert np.isfinite(result.stats[key])
    assert list(result.detections.columns) == [
        "class_name",
        "class_code",
        "area_m2",
        "geometry",
        "confidence",
    ]
    assert result.debug_paths

    pred, truth, _ = load_aligned_masks(result.mask_path, scene.files["truth_mask"])
    metrics = evaluate_masks(pred, truth)
    assert "water" in metrics["classes"]

    pred_shadow, truth_shadow, _ = load_aligned_masks(result.mask_path, scene.files["shadow_mask"])
    shadow_pixels = truth_shadow > 0
    water_on_shadow = (pred_shadow == 3) & shadow_pixels
    assert shadow_pixels.sum() > 0
    assert water_on_shadow.sum() / shadow_pixels.sum() <= 0.20


def test_registry_unknown_analyzer() -> None:
    from agridrone.core.errors import NotFoundError

    assert get_analyzer(AnalysisType.WATER).type == AnalysisType.WATER
    with pytest.raises(NotFoundError):
        get_analyzer(AnalysisType.WATER, "does-not-exist")
