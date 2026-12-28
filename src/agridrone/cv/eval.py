"""Evaluation utilities shared by water and gaps analyses (step 07)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import numpy as np
import rasterio
from PIL import Image
from rasterio.enums import Resampling
from rasterio.warp import reproject
from shapely.geometry import mapping, shape

from agridrone.core.classes import CLASS_NAMES, ClassCode
from agridrone.geo.crs import transform_geometry


def evaluate_masks(
    pred_mask: np.ndarray,
    truth_mask: np.ndarray,
    *,
    classes: list[int] | None = None,
) -> dict[str, Any]:
    """Compute per-class IoU/precision/recall and the confusion matrix."""
    pred = np.asarray(pred_mask)
    truth = np.asarray(truth_mask)
    if pred.shape != truth.shape:
        raise ValueError(f"Mask shapes differ: {pred.shape} vs {truth.shape}")
    if classes is None:
        classes = [int(code) for code in ClassCode if code not in {ClassCode.NODATA, ClassCode.IGNORE}]
    class_results: dict[str, dict[str, Any]] = {}
    for code in classes:
        name = CLASS_NAMES.get(ClassCode(code), str(code))
        pred_c = pred == code
        truth_c = truth == code
        tp = int(np.count_nonzero(pred_c & truth_c))
        fp = int(np.count_nonzero(pred_c & ~truth_c))
        fn = int(np.count_nonzero(~pred_c & truth_c))
        union = tp + fp + fn
        iou = float(tp / union) if union else 1.0
        precision = float(tp / (tp + fp)) if (tp + fp) else 1.0
        recall = float(tp / (tp + fn)) if (tp + fn) else 1.0
        class_results[name] = {
            "code": code,
            "iou": iou,
            "precision": precision,
            "recall": recall,
            "tp": tp,
            "fp": fp,
            "fn": fn,
        }
    labels = [CLASS_NAMES.get(ClassCode(code), str(code)) for code in classes]
    matrix = np.zeros((len(classes), len(classes)), dtype=np.int64)
    for row, truth_code in enumerate(classes):
        for col, pred_code in enumerate(classes):
            matrix[row, col] = int(np.count_nonzero((truth == truth_code) & (pred == pred_code)))
    return {
        "classes": class_results,
        "confusion_matrix": {"labels": labels, "matrix": matrix.tolist()},
        "water": class_results.get("water"),
    }


def _write_errors_png(path: Path, pred: np.ndarray, truth: np.ndarray, class_code: int) -> None:
    pred_c = pred == class_code
    truth_c = truth == class_code
    canvas = np.zeros((*pred.shape, 3), dtype=np.uint8)
    canvas[pred_c & truth_c] = (225, 225, 225)
    canvas[pred_c & ~truth_c] = (255, 40, 40)  # false positive, red
    canvas[~pred_c & truth_c] = (40, 80, 255)  # false negative, blue
    canvas[~pred_c & ~truth_c] = (25, 25, 25)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(canvas).save(path)


def load_aligned_masks(pred_path: Path, truth_path: Path) -> tuple[np.ndarray, np.ndarray, float]:
    """Read pred/truth masks, reprojecting truth to the prediction grid if needed."""
    pred_path = Path(pred_path)
    truth_path = Path(truth_path)
    with rasterio.open(pred_path) as pred_ds, rasterio.open(truth_path) as truth_ds:
        pred = pred_ds.read(1)
        truth = truth_ds.read(1)
        same_grid = (
            truth.shape == pred.shape
            and truth_ds.crs == pred_ds.crs
            and truth_ds.transform == pred_ds.transform
        )
        if not same_grid:
            aligned_truth = np.zeros(pred.shape, dtype=np.uint8)
            reproject(
                source=truth,
                destination=aligned_truth,
                src_transform=truth_ds.transform,
                src_crs=truth_ds.crs,
                src_nodata=0,
                dst_transform=pred_ds.transform,
                dst_crs=pred_ds.crs,
                dst_nodata=0,
                resampling=Resampling.nearest,
            )
            truth = aligned_truth
        pixel_area = abs(
            (pred_ds.transform.a * pred_ds.transform.e) - (pred_ds.transform.b * pred_ds.transform.d)
        )
    return pred, truth, float(pixel_area)


def evaluate_files(
    pred_path: Path,
    truth_path: Path,
    *,
    out_dir: Path | None = None,
    class_code: int = int(ClassCode.WATER),
) -> dict[str, Any]:
    """Evaluate two GeoTIFF/COG masks and write eval.json + errors.png."""
    pred_path = Path(pred_path)
    truth_path = Path(truth_path)
    pred, truth, pixel_area = load_aligned_masks(pred_path, truth_path)
    metrics = evaluate_masks(pred, truth)
    try:
        selected_name = CLASS_NAMES.get(ClassCode(class_code), str(class_code))
    except ValueError:
        selected_name = str(class_code)
    selected = metrics["classes"].get(selected_name) or {}
    pred_count = int(np.count_nonzero(pred == class_code))
    truth_count = int(np.count_nonzero(truth == class_code))
    rel_error = (
        abs(pred_count - truth_count) / truth_count if truth_count > 0 else (0.0 if pred_count == 0 else 1.0)
    )
    output_dir = Path(out_dir) if out_dir is not None else pred_path.parent
    output_dir.mkdir(parents=True, exist_ok=True)
    eval_json = output_dir / "eval.json"
    errors_png = output_dir / "errors.png"
    result: dict[str, Any] = {
        "pred": str(pred_path),
        "truth": str(truth_path),
        "class_code": class_code,
        "class_name": selected_name,
        "iou": float(selected.get("iou", 0.0)),
        "precision": float(selected.get("precision", 0.0)),
        "recall": float(selected.get("recall", 0.0)),
        "area_rel_error": float(rel_error),
        "area_pred_m2": float(pred_count * pixel_area),
        "area_truth_m2": float(truth_count * pixel_area),
        "pixel_area_m2": float(pixel_area),
        "metrics": metrics,
        "artifacts": {"eval_json": str(eval_json), "errors_png": str(errors_png)},
    }
    if class_code == int(ClassCode.WATER):
        result["water_area_rel_error"] = float(rel_error)
        result["water_area_pred_m2"] = float(pred_count * pixel_area)
        result["water_area_truth_m2"] = float(truth_count * pixel_area)
    eval_json.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    _write_errors_png(errors_png, pred, truth, class_code)
    return result


def rasterize_gap_truth(truth_gaps_path: Path, reference_path: Path) -> np.ndarray:
    """Rasterize WGS84 truth_gaps.geojson onto the prediction mask grid."""
    from rasterio.features import rasterize

    payload = json.loads(Path(truth_gaps_path).read_text(encoding="utf-8"))
    with rasterio.open(reference_path) as reference:
        if reference.crs is None:
            raise ValueError(f"Reference mask has no CRS: {reference_path}")
        shapes: list[tuple[dict[str, Any], int]] = []
        for feature in payload.get("features", []):
            geometry = shape(feature["geometry"])
            geometry = transform_geometry(geometry, "EPSG:4326", reference.crs)
            shapes.append((mapping(geometry), 1))
        return cast(
            np.ndarray,
            rasterize(
                shapes,
                out_shape=(reference.height, reference.width),
                transform=reference.transform,
                fill=0,
                dtype="uint8",
            ).astype(bool),
        )


def evaluate_gap_mask(pred_mask: np.ndarray, truth_mask: np.ndarray) -> dict[str, float]:
    """Binary gap metrics and relative gap-area error."""
    pred = np.asarray(pred_mask) == 6
    truth = np.asarray(truth_mask, dtype=bool)
    valid = np.asarray(pred_mask) > 0
    tp = int(np.count_nonzero(pred & truth))
    fp = int(np.count_nonzero(pred & ~truth))
    fn = int(np.count_nonzero(~pred & truth))
    union = tp + fp + fn
    valid_pixels = max(int(valid.sum()), 1)
    pred_pct = pred.sum() / valid_pixels * 100.0
    truth_pct = truth.sum() / valid_pixels * 100.0
    return {
        "iou": float(tp / union) if union else 1.0,
        "precision": float(tp / (tp + fp)) if (tp + fp) else 1.0,
        "recall": float(tp / (tp + fn)) if (tp + fn) else 1.0,
        "gap_pct_rel_error": float(abs(pred_pct - truth_pct) / truth_pct) if truth_pct else 0.0,
        "pred_gap_pct": float(pred_pct),
        "truth_gap_pct": float(truth_pct),
    }


def detections_to_geojson(detections: Any, path: Path) -> Path:
    """Write detections as an EPSG:4326 GeoJSON file using only shapely."""
    from pyproj import CRS

    gdf = detections
    if getattr(gdf, "crs", None) is not None:
        try:
            if CRS.from_user_input(gdf.crs).to_epsg() != 4326:
                gdf = gdf.to_crs(4326)
        except Exception:
            pass
    features: list[dict[str, Any]] = []
    for _, row in gdf.iterrows():
        properties = {key: row[key] for key in gdf.columns if key != "geometry"}
        for key, value in properties.items():
            if isinstance(value, (np.integer, np.floating)):
                properties[key] = value.item()
        features.append(
            {
                "type": "Feature",
                "properties": properties,
                "geometry": mapping(row.geometry),
            }
        )
    payload = {"type": "FeatureCollection", "features": features}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
