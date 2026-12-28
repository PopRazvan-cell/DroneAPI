"""Automatic selection between row and dense gap detectors."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
from affine import Affine

from agridrone.cv.gaps.rows import RowOrientation, estimate_row_fft

VALID_GAP_MODES = ("auto", "rows", "dense")


@dataclass(frozen=True, slots=True)
class ModeDecision:
    """Why a gap mode was selected."""

    mode: str
    orientation: RowOrientation | None
    reason: str


def choose_gap_mode(
    vegetation: np.ndarray,
    transform: Affine,
    *,
    pixel_size_m: float,
    params: Mapping[str, Any] | None = None,
) -> ModeDecision:
    """Choose rows when the vegetation FFT has a clear periodic row peak."""
    cfg = dict(params or {})
    requested = str(cfg.get("mode", "auto"))
    if requested not in VALID_GAP_MODES:
        raise ValueError(f"Unknown gaps mode: {requested}")
    if requested != "auto":
        return ModeDecision(requested, None, f"explicit mode={requested}")
    orientation = estimate_row_fft(vegetation, transform, pixel_size_m=pixel_size_m, params=cfg)
    if orientation is not None and orientation.is_periodic:
        return ModeDecision(
            "rows",
            orientation,
            f"FFT peak ratio {orientation.confidence:.0f} with spacing {orientation.spacing_m:.2f} m",
        )
    confidence = orientation.confidence if orientation is not None else 0.0
    return ModeDecision("dense", orientation, f"FFT peak ratio {confidence:.0f} below threshold")
