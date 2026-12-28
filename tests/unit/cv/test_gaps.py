"""Tests for vegetation, dense, rows and auto gap baselines (step 08)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import rasterio
from rio_cogeo.cogeo import cog_validate
from shapely.geometry import shape

from agridrone.cv.common.base import AnalysisInput, AnalysisType
from agridrone.cv.eval import evaluate_gap_mask, rasterize_gap_truth
from agridrone.cv.gaps.auto import choose_gap_mode
from agridrone.cv.gaps.rows import detect_gaps_rows, estimate_row_fft
from agridrone.cv.gaps.vegetation import detect_vegetation
from agridrone.cv.registry import get_analyzer
from agridrone.geo.clip import clip_to_parcel
from agridrone.geo.crs import to_utm
from agridrone.mock.synthetic.scene import SceneResult


def _parcel_utm(scene: SceneResult) -> object:
    payload = json.loads(scene.files["parcel"].read_text(encoding="utf-8"))
    return to_utm(shape(payload["features"][0]["geometry"]))


def test_vegetation_mask_separates_crop_from_weed_and_shadow() -> None:
    rgb = np.full((64, 64, 3), [123, 88, 60], dtype=np.uint8)
    rgb[8:32, 8:32] = [58, 116, 48]
    rgb[40:56, 40:56] = [150, 155, 55]
    # Shadow scales RGB but preserves chromaticity.
    rgb[8:32, 8:32] = (rgb[8:32, 8:32].astype(np.float32) * 0.55).astype(np.uint8)
    detection = detect_vegetation(rgb, np.ones((64, 64), dtype=bool))
    assert detection.vegetation.sum() == 24 * 24
    assert detection.weed.sum() == 16 * 16
    assert not np.any(detection.vegetation & detection.weed)
    alt = detect_vegetation(
        rgb,
        np.ones((64, 64), dtype=bool),
        {"index": "exg_minus_exr", "veg_method": "fixed", "min_exg": 0.5},
    )
    assert alt.vegetation.sum() == 24 * 24
    assert alt.weed.sum() == 16 * 16


def _clip_to_window(array: np.ndarray, clipped: object) -> np.ndarray:
    window = clipped.window  # type: ignore[attr-defined]
    row = int(window.row_off)
    col = int(window.col_off)
    height = int(window.height)
    width = int(window.width)
    return array[row : row + height, col : col + width]


def test_weeds_inside_gap_do_not_fill_it(rows_scene: SceneResult) -> None:
    parcel = _parcel_utm(rows_scene)
    clipped = clip_to_parcel(rows_scene.files["orthophoto"], parcel)  # type: ignore[arg-type]
    truth_full = rasterize_gap_truth(rows_scene.files["truth_gaps"], rows_scene.files["orthophoto"])
    truth = _clip_to_window(truth_full, clipped)
    assert truth.any()
    rgb = clipped.data.transpose(1, 2, 0).copy()
    # Replace gap pixels with yellow-green weed color: weeds are vegetation in
    # raw RGB, but must not be counted as crop cover.
    rgb[truth] = [150, 155, 55]
    detection = detect_vegetation(rgb, clipped.valid_mask)
    assert float(detection.weed[truth].mean()) >= 0.90
    assert not detection.vegetation[truth].any()
    orientation = estimate_row_fft(detection.vegetation, clipped.transform, pixel_size_m=clipped.transform.a)
    gaps = detect_gaps_rows(
        rgb,
        clipped.valid_mask,
        clipped.transform,
        clipped.crs,
        parcel,  # type: ignore[arg-type]
        pixel_size_m=clipped.transform.a,
        orientation=orientation,
    )
    assert float(gaps.gap_mask[truth].mean()) >= 0.85


def test_rows_fft_estimate_and_gap_detection(rows_scene: SceneResult) -> None:
    parcel = _parcel_utm(rows_scene)
    scene_json = json.loads(rows_scene.files["scene"].read_text(encoding="utf-8"))
    clipped = clip_to_parcel(rows_scene.files["orthophoto"], parcel)  # type: ignore[arg-type]
    rgb = clipped.data.transpose(1, 2, 0)
    vegetation = detect_vegetation(rgb, clipped.valid_mask).vegetation
    orientation = estimate_row_fft(vegetation, clipped.transform, pixel_size_m=clipped.transform.a)
    assert orientation is not None
    assert orientation.is_periodic
    angle_error = abs((orientation.angle_deg - scene_json["row_angle_deg"] + 90) % 180 - 90)
    assert angle_error <= 1.0
    assert abs(orientation.spacing_m - scene_json["row_spacing_m"]) / scene_json["row_spacing_m"] <= 0.05

    result = get_analyzer(AnalysisType.GAPS).run(
        AnalysisInput(
            ortho_path=rows_scene.files["orthophoto"],
            parcel_geom_utm=parcel,  # type: ignore[arg-type]
            params={"mode": "auto", "write_debug": False},
        ),
        Path(rows_scene.out_dir.parent / "rows_out"),
    )
    assert result.stats["selected_rows"] == 1.0
    assert result.stats["rows_detected"] >= 3
    truth = rasterize_gap_truth(rows_scene.files["truth_gaps"], result.mask_path)
    with rasterio.open(result.mask_path) as dataset:
        pred = dataset.read(1)
    metrics = evaluate_gap_mask(pred, truth)
    assert metrics["recall"] >= 0.85
    assert metrics["gap_pct_rel_error"] <= 0.15
    assert cog_validate(result.mask_path)[0]


def test_dense_gap_detection_and_auto_mode(dense_scene: SceneResult, tmp_path: Path) -> None:
    parcel = _parcel_utm(dense_scene)
    clipped = clip_to_parcel(dense_scene.files["orthophoto"], parcel)  # type: ignore[arg-type]
    vegetation = detect_vegetation(clipped.data.transpose(1, 2, 0), clipped.valid_mask).vegetation
    decision = choose_gap_mode(vegetation, clipped.transform, pixel_size_m=clipped.transform.a)
    assert decision.mode == "dense"

    result = get_analyzer(AnalysisType.GAPS).run(
        AnalysisInput(
            ortho_path=dense_scene.files["orthophoto"],
            parcel_geom_utm=parcel,  # type: ignore[arg-type]
            params={"mode": "auto", "write_debug": False},
        ),
        tmp_path / "dense_out",
    )
    assert result.stats["selected_rows"] == 0.0
    truth = rasterize_gap_truth(dense_scene.files["truth_gaps"], result.mask_path)
    with rasterio.open(result.mask_path) as dataset:
        pred = dataset.read(1)
    metrics = evaluate_gap_mask(pred, truth)
    assert metrics["iou"] >= 0.70
    assert metrics["gap_pct_rel_error"] <= 0.10
    assert cog_validate(result.mask_path)[0]
    assert set(result.detections["class_name"].unique()) <= {"gap", "weed"}


def test_gap_mask_metric() -> None:
    pred = np.zeros((10, 10), dtype=np.uint8)
    pred[:, :] = 2
    pred[2:6, 2:6] = 6
    truth = np.zeros((10, 10), dtype=bool)
    truth[2:6, 2:6] = True
    metrics = evaluate_gap_mask(pred, truth)
    assert metrics["iou"] == 1.0
    assert metrics["gap_pct_rel_error"] == 0.0
