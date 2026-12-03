"""Deterministic fractal noise and mask helpers."""

from __future__ import annotations

import numpy as np
from scipy import ndimage


def _resize_to(array: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    height, width = shape
    zoom = (height / array.shape[0], width / array.shape[1])
    resized = ndimage.zoom(array, zoom, order=1, mode="reflect")
    if resized.shape[0] < height or resized.shape[1] < width:
        pad_h = max(0, height - resized.shape[0])
        pad_w = max(0, width - resized.shape[1])
        resized = np.pad(resized, ((0, pad_h), (0, pad_w)), mode="reflect")
    return resized[:height, :width].astype(np.float32, copy=False)


def fractal_noise(
    shape: tuple[int, int],
    rng: np.random.Generator,
    *,
    base: tuple[int, int] = (8, 8),
    octaves: int = 5,
    persistence: float = 0.55,
) -> np.ndarray:
    """Return a deterministic fractal noise field in [0, 1]."""
    height, width = shape
    result = np.zeros(shape, dtype=np.float32)
    total = 0.0
    amplitude = 1.0
    for octave in range(octaves):
        grid_shape = (base[0] * 2**octave, base[1] * 2**octave)
        layer = rng.random(grid_shape).astype(np.float32)
        result += amplitude * _resize_to(layer, (height, width))
        total += amplitude
        amplitude *= persistence
    result /= total
    minimum = float(result.min())
    maximum = float(result.max())
    if maximum - minimum < 1e-9:
        return np.zeros(shape, dtype=np.float32)
    return ((result - minimum) / (maximum - minimum)).astype(np.float32, copy=False)


def soft_alpha(mask: np.ndarray, sigma_px: float) -> np.ndarray:
    if sigma_px <= 0:
        return mask.astype(np.float32)
    return ndimage.gaussian_filter(mask.astype(np.float32), sigma=sigma_px, mode="nearest")


def disk_structure(radius_px: int) -> np.ndarray:
    radius_px = max(1, int(radius_px))
    yy, xx = np.mgrid[-radius_px : radius_px + 1, -radius_px : radius_px + 1]
    return (xx * xx + yy * yy <= radius_px * radius_px).astype(bool)
