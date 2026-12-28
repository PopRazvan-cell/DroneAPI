"""Evaluation metrics and artifact tests."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import rasterio
from PIL import Image
from rasterio.transform import from_origin

from agridrone.cv.eval import evaluate_files, evaluate_masks


def _write_mask(path: Path, mask: np.ndarray) -> Path:
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=mask.shape[1],
        height=mask.shape[0],
        count=1,
        dtype="uint8",
        crs="EPSG:32635",
        transform=from_origin(500_000, 5_000_000, 1.0, 1.0),
        nodata=0,
    ) as dataset:
        dataset.write(mask, 1)
    return path


def test_evaluate_masks_confusion_and_water_metrics() -> None:
    truth = np.zeros((10, 10), dtype=np.uint8)
    truth[:, :] = 1
    truth[2:6, 2:6] = 3
    pred = truth.copy()
    pred[6:8, 2:4] = 3  # 4 FP pixels
    pred[2, 5] = 1  # 1 FN pixel
    metrics = evaluate_masks(pred, truth)
    water = metrics["water"]
    assert water is not None
    assert water["tp"] == 15
    assert water["fp"] == 4
    assert water["fn"] == 1
    assert water["iou"] == 15 / 20
    assert water["precision"] == 15 / 19
    assert water["recall"] == 15 / 16
    labels = metrics["confusion_matrix"]["labels"]
    matrix = metrics["confusion_matrix"]["matrix"]
    assert labels[2] == "water" and len(matrix) == len(labels)


def test_evaluate_files_writes_json_and_overlay(tmp_path: Path) -> None:
    truth = np.zeros((12, 12), dtype=np.uint8)
    truth[2:8, 2:8] = 3
    pred = truth.copy()
    pred[8:10, 2:4] = 3
    truth_path = _write_mask(tmp_path / "truth.tif", truth)
    pred_path = _write_mask(tmp_path / "pred.tif", pred)
    report = evaluate_files(pred_path, truth_path, out_dir=tmp_path / "eval")
    assert report["iou"] == 36 / 40
    assert report["water_area_rel_error"] == 4 / 36
    eval_json = tmp_path / "eval" / "eval.json"
    errors_png = tmp_path / "eval" / "errors.png"
    assert eval_json.is_file() and errors_png.is_file()
    payload = json.loads(eval_json.read_text(encoding="utf-8"))
    assert payload["iou"] == report["iou"]
    image = np.asarray(Image.open(errors_png))
    assert image.shape == (12, 12, 3)
    # False positive pixels are red, true positives are light.
    assert tuple(image[8, 2]) == (255, 40, 40)
    assert tuple(image[3, 3]) == (225, 225, 225)


def test_evaluate_files_supports_gap_class(tmp_path: Path) -> None:
    truth = np.full((10, 10), 2, dtype=np.uint8)
    truth[2:5, 2:5] = 6
    pred = truth.copy()
    pred[5, 2] = 6  # one false positive gap pixel
    truth_path = _write_mask(tmp_path / "truth_gap.tif", truth)
    pred_path = _write_mask(tmp_path / "pred_gap.tif", pred)
    report = evaluate_files(pred_path, truth_path, out_dir=tmp_path / "gap_eval", class_code=6)
    assert report["class_name"] == "gap"
    assert report["iou"] == 9 / 10
    assert report["area_rel_error"] == 1 / 9
    assert "water_area_rel_error" not in report
    assert json.loads((tmp_path / "gap_eval" / "eval.json").read_text())["class_code"] == 6
