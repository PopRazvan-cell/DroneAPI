"""Image quality helpers (pure, file-based)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

BLUR_THRESHOLD = 40.0


def blur_score(path: Path, max_size: int = 1024) -> float:
    """Return Laplacian variance; lower means blurrier."""
    with Image.open(path) as image:
        grayscale = image.convert("L")
        grayscale.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
        array = np.asarray(grayscale, dtype=np.float32)
    if array.size == 0:
        return 0.0
    return float(ndimage.laplace(array).var())


def is_blurry(score: float, threshold: float = BLUR_THRESHOLD) -> bool:
    return score < threshold
