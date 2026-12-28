"""Crop vegetation and weed masks from RGB (step 08)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, cast

import numpy as np
from skimage.filters import threshold_otsu

DEFAULT_VEGETATION_PARAMS: dict[str, Any] = {
    "veg_method": "otsu",  # otsu | fixed
    "index": "exg",  # exg | exg_minus_exr
    "min_exg": 0.18,
    "green_dominance_min": 0.10,
    "weed_min_exg": 0.15,
    "weed_green_dominance_min": -0.02,
    "weed_green_dominance_max": 0.08,
    "min_value": 0.04,
}


@dataclass(frozen=True, slots=True)
class VegetationDetection:
    """Binary crop vegetation and weed masks plus the continuous index."""

    vegetation: np.ndarray
    weed: np.ndarray
    index: np.ndarray
    threshold: float


def _to_rgb_hwc(rgb: np.ndarray) -> np.ndarray:
    array = np.asarray(rgb, dtype=np.float32)
    if array.ndim == 3 and array.shape[0] in (3, 4) and array.shape[2] not in (3, 4):
        array = np.transpose(array, (1, 2, 0))
    if array.ndim != 3 or array.shape[2] < 3:
        raise ValueError("Expected an RGB raster with at least 3 channels")
    array = array[..., :3]
    return np.clip(array / 255.0 if array.max() > 1.0 else array, 0.0, 1.0).astype(np.float32)


def vegetation_indices(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (ExG, green dominance g_c-r_c, value) on illumination-invariant chromaticity."""
    image = _to_rgb_hwc(rgb)
    total = np.maximum(image.sum(axis=2), 1e-6)
    r_c = image[..., 0] / total
    g_c = image[..., 1] / total
    b_c = image[..., 2] / total
    exg = 2.0 * g_c - r_c - b_c
    green_dominance = g_c - r_c
    value = image.max(axis=2)
    return exg.astype(np.float32), green_dominance.astype(np.float32), value.astype(np.float32)


def detect_vegetation(
    rgb: np.ndarray,
    valid_mask: np.ndarray,
    params: Mapping[str, Any] | None = None,
) -> VegetationDetection:
    """Separate crop vegetation (green) from soil and yellow weeds.

    ExG uses normalized RGB, so multiplicative shadows do not change the
    decision. Crop plants have a high green dominance; yellow-green weeds have
    positive ExG but low green dominance and are kept out of the crop mask.
    """
    cfg = dict(DEFAULT_VEGETATION_PARAMS)
    if params:
        cfg.update(params)
    exg, green_dominance, value = vegetation_indices(rgb)
    valid = np.asarray(valid_mask, dtype=bool)
    if valid.shape != exg.shape:
        raise ValueError("valid_mask shape does not match RGB")
    if cfg["index"] == "exg_minus_exr":
        # ExG - ExR, where ExR = 1.4R - G on normalized channels.
        total = np.maximum(_to_rgb_hwc(rgb).sum(axis=2), 1e-6)
        image = _to_rgb_hwc(rgb)
        exr = 1.4 * image[..., 0] / total - image[..., 1] / total
        index = (exg - exr).astype(np.float32)
    else:
        index = exg
    threshold = float(cfg["min_exg"])
    if cfg["veg_method"] == "otsu":
        sample = index[::4, ::4][valid[::4, ::4]]
        if sample.size and float(sample.max()) > float(sample.min()):
            threshold = max(threshold, float(threshold_otsu(sample)))  # type: ignore[no-untyped-call]
    vegetation = (
        valid
        & (index >= threshold)
        & (green_dominance >= float(cfg["green_dominance_min"]))
        & (value >= float(cfg["min_value"]))
    )
    weed = (
        valid
        & (exg >= float(cfg["weed_min_exg"]))
        & (green_dominance >= float(cfg["weed_green_dominance_min"]))
        & (green_dominance < float(cfg["weed_green_dominance_max"]))
        & (value >= float(cfg["min_value"]))
        & ~vegetation
    )
    return VegetationDetection(
        vegetation=cast(np.ndarray, vegetation),
        weed=cast(np.ndarray, weed),
        index=index,
        threshold=threshold,
    )


def vegetation_cover_pct(vegetation: np.ndarray, valid_mask: np.ndarray) -> float:
    """Return crop vegetation coverage as a percentage of valid parcel pixels."""
    valid = int(np.asarray(valid_mask, dtype=bool).sum())
    if valid == 0:
        return 0.0
    return float(np.asarray(vegetation, dtype=bool).sum() / valid * 100.0)
