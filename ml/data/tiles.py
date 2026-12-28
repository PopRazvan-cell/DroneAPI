"""Common 512x512 tile helpers shared by all step 09 converters."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import cast

import numpy as np
import rasterio
from PIL import Image

IGNORE_CODE = 255
TILE_SIZE = 512
# Contract §5 codes plus ignore. 0 is nodata and is not produced by converters.
VALID_MASK_CODES = frozenset({0, 1, 2, 3, 4, 5, 6, 7, 255})
TRAIN_MASK_CODES = frozenset({1, 2, 3, 4, 5, 6, 7, 255})


@dataclass(frozen=True, slots=True)
class TileWindow:
    """Top-left pixel offset of one tile window (edges may need padding)."""

    row: int
    col: int


def iter_tile_windows(height: int, width: int, tile_size: int = TILE_SIZE) -> list[TileWindow]:
    """Return regular non-overlapping tile offsets; edge windows are padded later."""
    if height <= 0 or width <= 0:
        raise ValueError("Raster dimensions must be positive")
    if tile_size <= 0:
        raise ValueError("tile_size must be positive")
    return [
        TileWindow(row=row, col=col)
        for row in range(0, height, tile_size)
        for col in range(0, width, tile_size)
    ]


def pad_tile(
    image: np.ndarray,
    mask: np.ndarray,
    window: TileWindow,
    tile_size: int = TILE_SIZE,
    *,
    nir: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray | None]:
    """Crop one tile and pad right/bottom with RGB=0, mask=255 (ignore), NIR=0."""
    if image.ndim != 3 or image.shape[2] != 3:
        raise ValueError(f"Expected HxWx3 RGB image, got {image.shape}")
    if mask.shape != image.shape[:2]:
        raise ValueError(f"Mask shape {mask.shape} does not match image {image.shape[:2]}")
    height, width = mask.shape
    y0, x0 = window.row, window.col
    y1, x1 = min(y0 + tile_size, height), min(x0 + tile_size, width)
    tile_image = np.zeros((tile_size, tile_size, 3), dtype=np.uint8)
    tile_mask = np.full((tile_size, tile_size), IGNORE_CODE, dtype=np.uint8)
    tile_image[: y1 - y0, : x1 - x0] = image[y0:y1, x0:x1]
    tile_mask[: y1 - y0, : x1 - x0] = mask[y0:y1, x0:x1]
    tile_nir: np.ndarray | None = None
    if nir is not None:
        if nir.shape != (height, width):
            raise ValueError(f"NIR shape {nir.shape} does not match mask {mask.shape}")
        tile_nir = np.zeros((tile_size, tile_size), dtype=np.uint8)
        tile_nir[: y1 - y0, : x1 - x0] = nir[y0:y1, x0:x1]
    return tile_image, tile_mask, tile_nir


def read_rgb_image(path: Path) -> np.ndarray:
    """Read an RGB PNG/JPG/TIFF as HxWx3 uint8 without changing the grid."""
    path = Path(path)
    if path.suffix.lower() in {".tif", ".tiff"}:
        with rasterio.open(path) as dataset:
            if dataset.count < 3:
                raise ValueError(f"Expected at least 3 bands in {path}, got {dataset.count}")
            array = dataset.read([1, 2, 3]).transpose(1, 2, 0)
            if array.dtype != np.uint8:
                if np.issubdtype(array.dtype, np.floating):
                    max_value = float(np.nanmax(array)) if array.size else 0.0
                    scale = 255.0 if max_value <= 1.0 else 1.0
                    array = np.clip(array * scale, 0, 255).astype(np.uint8)
                else:
                    array = np.clip(array, 0, 255).astype(np.uint8)
            return cast(np.ndarray, array)
    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"), dtype=np.uint8)


def resample_to_gsd(
    image: np.ndarray,
    mask: np.ndarray,
    source_gsd_m: float,
    target_gsd_m: float | None,
    *,
    nir: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray | None, float]:
    """Resample RGB/mask/NIR to a target GSD; mask uses nearest (no new labels)."""
    if source_gsd_m <= 0:
        raise ValueError("source_gsd_m must be positive")
    if target_gsd_m is None or abs(target_gsd_m - source_gsd_m) < 1e-9:
        return image.copy(), mask.copy(), None if nir is None else nir.copy(), float(source_gsd_m)
    if target_gsd_m <= 0:
        raise ValueError("target_gsd_m must be positive")
    height, width = mask.shape
    scale = source_gsd_m / target_gsd_m
    new_size = (max(1, round(width * scale)), max(1, round(height * scale)))
    image_resized = np.asarray(
        Image.fromarray(image, mode="RGB").resize(new_size, Image.Resampling.LANCZOS), dtype=np.uint8
    )
    # NEAREST is mandatory: interpolating class codes invents invalid classes.
    mask_resized = np.asarray(
        Image.fromarray(mask, mode="L").resize(new_size, Image.Resampling.NEAREST), dtype=np.uint8
    )
    nir_resized = None
    if nir is not None:
        nir_resized = np.asarray(
            Image.fromarray(nir, mode="L").resize(new_size, Image.Resampling.BILINEAR), dtype=np.uint8
        )
    return image_resized, mask_resized, nir_resized, float(target_gsd_m)


def sanitize_id(value: str) -> str:
    """Make a filesystem/tile-id-safe token."""
    return "".join(char if char.isalnum() or char in "-_" else "_" for char in value)


def classes_present(mask: np.ndarray) -> list[int]:
    """Sorted valid class codes present in a mask, excluding ignore."""
    values = sorted(int(value) for value in np.unique(mask))
    return [value for value in values if value != IGNORE_CODE]


def assert_valid_mask(mask: np.ndarray) -> None:
    """Raise if a training mask contains a code outside §5 + ignore."""
    unknown = sorted(set(int(v) for v in np.unique(mask)) - VALID_MASK_CODES)
    if unknown:
        raise ValueError(f"Mask contains non-contract class codes: {unknown}")
