"""Convert Agriculture-Vision tiles to the common §5 format.

The dataset's annotations are anomaly masks, not full semantic labels.  Only
target anomaly pixels get a §5 code; every other pixel stays ``255`` (ignore):
  standing_water / water -> 3 (water)
  planter_skip           -> 6 (gap, following step 08's output overlay code)
  weed_cluster           -> 5 (weed)
This deliberately does not guess soil/vegetation everywhere else.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
from PIL import Image

from ml.data.licenses import source_license
from ml.data.manifest import TileRecord, write_manifest
from ml.data.tiles import (
    IGNORE_CODE,
    TILE_SIZE,
    assert_valid_mask,
    classes_present,
    iter_tile_windows,
    pad_tile,
    read_rgb_image,
    resample_to_gsd,
    sanitize_id,
)

LOGGER = logging.getLogger(__name__)
LabelVersion = Literal["2020", "2021", "auto"]

# Combined-mask index maps for the two official label versions.
AV2020_INDEX_TO_CODE: dict[int, int] = {
    0: IGNORE_CODE,  # background (unlabelled crop/soil)
    1: IGNORE_CODE,  # cloud_shadow
    2: IGNORE_CODE,  # double_plant
    3: 6,            # planter_skip -> gap
    4: 3,            # standing_water -> water
    5: IGNORE_CODE,  # waterway (not a §5 class here)
    6: 5,            # weed_cluster -> weed
}
AV2021_INDEX_TO_CODE: dict[int, int] = {
    0: IGNORE_CODE,  # background
    1: IGNORE_CODE,  # double_plant
    2: IGNORE_CODE,  # drydown
    3: IGNORE_CODE,  # endrow
    4: IGNORE_CODE,  # nutrient_deficiency
    5: 6,            # planter_skip -> gap
    6: 3,            # water -> water
    7: IGNORE_CODE,  # waterway
    8: 5,            # weed_cluster -> weed
}
TARGET_PATTERN_CODES: dict[str, int] = {
    "standing_water": 3,
    "water": 3,
    "planter_skip": 6,
    "weed_cluster": 5,
}
PATTERN_PRIORITY = ("standing_water", "water", "planter_skip", "weed_cluster")


@dataclass(frozen=True, slots=True)
class AgricultureVisionTile:
    """Paths of one 512x512 Agriculture-Vision sample."""

    split: str
    scene: str
    rgb_path: Path
    nir_path: Path | None = None
    valid_mask_path: Path | None = None
    boundary_path: Path | None = None
    combined_label_path: Path | None = None
    binary_labels: dict[str, Path] | None = None


def _first_existing(root: Path, candidates: list[str]) -> Path | None:
    for candidate in candidates:
        path = root / candidate
        if path.exists():
            return path
    return None


def discover_agriculture_vision(root: Path) -> list[AgricultureVisionTile]:
    """Discover official 2020/2021 train/val layouts under ``root``."""
    root = Path(root)
    split_dirs = {
        "train": root / "train",
        "val": root / "val",
        "test": root / "test",
    }
    if not any(path.is_dir() for path in split_dirs.values()):
        # Also accept a single split folder passed directly.
        if (root / "images").is_dir():
            split_dirs = {"train": root}
        else:
            return []
    tiles: list[AgricultureVisionTile] = []
    for split, split_dir in split_dirs.items():
        if not split_dir.is_dir():
            continue
        rgb_dir = _first_existing(
            split_dir,
            ["images/rgb", "images/RGB", "rgb", "images"],
        )
        if rgb_dir is None or not rgb_dir.is_dir():
            continue
        nir_dir = _first_existing(split_dir, ["images/nir", "images/NIR", "nir"])
        valid_dir = _first_existing(split_dir, ["masks", "valid_masks"])
        boundary_dir = _first_existing(split_dir, ["boundaries", "boundary"])
        labels_dir = _first_existing(split_dir, ["labels", "labels_masks"])
        rgb_files = sorted(
            path
            for path in rgb_dir.iterdir()
            if path.is_file() and path.suffix.lower() in {".jpg", ".jpeg", ".png", ".tif", ".tiff"}
        )
        for rgb_path in rgb_files:
            stem = rgb_path.stem
            nir_path = None
            if nir_dir is not None:
                for suffix in (".png", ".jpg", ".jpeg", ".tif"):
                    candidate = nir_dir / f"{stem}{suffix}"
                    if candidate.is_file():
                        nir_path = candidate
                        break
            valid_mask_path = None
            if valid_dir is not None:
                for suffix in (".png", ".jpg", ".tif"):
                    candidate = valid_dir / f"{stem}{suffix}"
                    if candidate.is_file():
                        valid_mask_path = candidate
                        break
            boundary_path = None
            if boundary_dir is not None:
                for suffix in (".png", ".jpg", ".tif"):
                    candidate = boundary_dir / f"{stem}{suffix}"
                    if candidate.is_file():
                        boundary_path = candidate
                        break
            combined = None
            binary: dict[str, Path] = {}
            if labels_dir is not None and labels_dir.is_dir():
                for suffix in (".png", ".jpg", ".tif"):
                    candidate = labels_dir / f"{stem}{suffix}"
                    if candidate.is_file():
                        combined = candidate
                        break
                if combined is None:
                    for child in labels_dir.iterdir():
                        if not child.is_dir():
                            continue
                        pattern = child.name.lower()
                        for suffix in (".png", ".jpg", ".tif"):
                            candidate = child / f"{stem}{suffix}"
                            if candidate.is_file():
                                binary[pattern] = candidate
                                break
            if combined is None and not binary:
                # Unlabelled split such as test; skip rather than pretending
                # all pixels are ignore.
                continue
            field_id = stem.split("_", 1)[0]
            tiles.append(
                AgricultureVisionTile(
                    split=split,
                    scene=field_id,
                    rgb_path=rgb_path,
                    nir_path=nir_path,
                    valid_mask_path=valid_mask_path,
                    boundary_path=boundary_path,
                    combined_label_path=combined,
                    binary_labels=binary or None,
                )
            )
    return tiles


def _read_index_mask(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        if image.mode in {"P", "L", "I"}:
            return np.asarray(image, dtype=np.uint8)
        array = np.asarray(image.convert("RGB"), dtype=np.uint8)
    if array.ndim == 3:
        if np.all(array[..., 0] == array[..., 1]) and np.all(array[..., 1] == array[..., 2]):
            return array[..., 0].astype(np.uint8)
        raise ValueError(f"Combined label must be an index/palette PNG, got RGB colours: {path}")
    return array.astype(np.uint8)


def decode_agriculture_vision_combined_label(
    label: np.ndarray, *, label_version: LabelVersion = "2020"
) -> np.ndarray:
    """Map a combined Agriculture-Vision index mask to §5 anomaly codes."""
    array = np.asarray(label, dtype=np.uint8)
    mapping = AV2020_INDEX_TO_CODE if label_version != "2021" else AV2021_INDEX_TO_CODE
    if label_version == "auto":
        maximum = int(array.max()) if array.size else 0
        mapping = AV2021_INDEX_TO_CODE if maximum > 6 else AV2020_INDEX_TO_CODE
    mapping_array = np.full(max(max(mapping) + 1, int(array.max()) + 1), IGNORE_CODE, dtype=np.uint8)
    for source, target in mapping.items():
        mapping_array[source] = target
    return mapping_array[array]


def decode_agriculture_vision_binary_labels(
    binary_masks: dict[str, np.ndarray],
) -> np.ndarray:
    """Combine separate binary anomaly masks into one §5 code mask."""
    if not binary_masks:
        raise ValueError("No binary masks supplied")
    shape = next(iter(binary_masks.values())).shape
    codes = np.full(shape, IGNORE_CODE, dtype=np.uint8)
    # Priority: water > planter_skip (gap) > weed_cluster. Non-target patterns
    # stay ignore because the dataset does not provide full semantic labels.
    for name in PATTERN_PRIORITY:
        if name not in binary_masks:
            continue
        mask = np.asarray(binary_masks[name]) > 127
        if mask.shape != shape:
            raise ValueError(f"Binary label shape mismatch for {name}: {mask.shape} vs {shape}")
        code = TARGET_PATTERN_CODES[name]
        codes[(codes == IGNORE_CODE) & mask] = code
    return codes


def _read_valid_region(path: Path | None, shape: tuple[int, int]) -> np.ndarray:
    if path is None:
        return np.ones(shape, dtype=bool)
    with Image.open(path) as image:
        array = np.asarray(image.convert("L"), dtype=np.uint8)
    if array.shape != shape:
        raise ValueError(f"Invalid mask shape {array.shape} does not match image {shape} in {path}")
    return array > 0


def convert_agriculture_vision_dataset(
    root: Path,
    out_dir: Path,
    *,
    tile_size: int = TILE_SIZE,
    target_gsd_m: float | None = None,
    source_gsd_m: float = 0.10,
    label_version: LabelVersion = "2020",
    max_tiles: int | None = None,
    split_seed: int = 42,
    overwrite: bool = False,
) -> list[TileRecord]:
    """Convert an authorised local Agriculture-Vision copy to common tiles.

    Licence is non-commercial research only and redistribution is prohibited.
    Converted tiles are for local experiments and must not be committed.
    """
    root = Path(root)
    out_dir = Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()) and not overwrite:
        raise FileExistsError(f"Output directory is not empty: {out_dir}")
    samples = discover_agriculture_vision(root)
    if not samples:
        raise FileNotFoundError(
            f"No labelled Agriculture-Vision tiles found under {root}; "
            "expected {train,val}/images/rgb + labels/{,pattern}/"
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    licence = source_license("agriculture_vision")
    records: list[TileRecord] = []
    for sample in samples:
        if max_tiles is not None and len(records) >= max_tiles:
            break
        image = read_rgb_image(sample.rgb_path)
        height, width = image.shape[:2]
        valid = _read_valid_region(sample.valid_mask_path, (height, width))
        if sample.boundary_path is not None:
            valid &= _read_valid_region(sample.boundary_path, (height, width))
        nir = None
        if sample.nir_path is not None:
            with Image.open(sample.nir_path) as nir_image:
                nir_array = np.asarray(nir_image.convert("L"), dtype=np.uint8)
            if nir_array.shape != (height, width):
                raise ValueError(f"NIR shape mismatch in {sample.nir_path}")
            nir = nir_array
        if sample.combined_label_path is not None:
            raw_label = _read_index_mask(sample.combined_label_path)
            if raw_label.shape != (height, width):
                raise ValueError(f"Label shape mismatch in {sample.combined_label_path}")
            mask = decode_agriculture_vision_combined_label(raw_label, label_version=label_version)
        else:
            assert sample.binary_labels is not None
            masks: dict[str, np.ndarray] = {}
            for pattern, path in sample.binary_labels.items():
                raw = _read_index_mask(path)
                if raw.shape != (height, width):
                    raise ValueError(f"Binary label shape mismatch in {path}")
                masks[pattern] = raw
            mask = decode_agriculture_vision_binary_labels(masks)
        mask[~valid] = IGNORE_CODE
        assert_valid_mask(mask)
        image, mask, nir, out_gsd = resample_to_gsd(
            image, mask, source_gsd_m, target_gsd_m, nir=nir
        )
        height, width = mask.shape
        for window in iter_tile_windows(height, width, tile_size):
            if max_tiles is not None and len(records) >= max_tiles:
                break
            tile_image, tile_mask, tile_nir = pad_tile(image, mask, window, tile_size, nir=nir)
            valid_fraction = float(np.mean(tile_mask != IGNORE_CODE))
            if valid_fraction == 0.0:
                continue
            tile_id = (
                f"agriculture_vision_{sanitize_id(sample.split)}_"
                f"{sanitize_id(sample.scene)}_r{window.row:04d}_c{window.col:04d}"
            )
            image_rel = f"images/{tile_id}.png"
            mask_rel = f"masks/{tile_id}.png"
            nir_rel = None
            (out_dir / "images").mkdir(parents=True, exist_ok=True)
            (out_dir / "masks").mkdir(parents=True, exist_ok=True)
            Image.fromarray(tile_image, mode="RGB").save(out_dir / image_rel)
            Image.fromarray(tile_mask, mode="L").save(out_dir / mask_rel)
            if tile_nir is not None:
                (out_dir / "nir").mkdir(parents=True, exist_ok=True)
                nir_rel = f"nir/{tile_id}.png"
                Image.fromarray(tile_nir, mode="L").save(out_dir / nir_rel)
            records.append(
                TileRecord(
                    tile_id=tile_id,
                    source="agriculture_vision",
                    scene=sample.scene,
                    split=sample.split,
                    gsd_m=out_gsd,
                    image_path=image_rel,
                    mask_path=mask_rel,
                    tile_x=window.col,
                    tile_y=window.row,
                    width=tile_size,
                    height=tile_size,
                    classes_present=classes_present(tile_mask),
                    valid_fraction=valid_fraction,
                    ignore_fraction=1.0 - valid_fraction,
                    license=licence.license,
                    license_url=licence.license_url,
                    commercial_use=licence.commercial_use,
                    redistribution=licence.redistribution,
                    license_verified_at=licence.verified_at,
                    source_url=licence.source_url,
                    nir_path=nir_rel,
                    notes=(
                        "Anomaly-only labels: water->3, planter_skip->6, weed_cluster->5; "
                        "background and other anomalies are ignore=255. Non-commercial research only."
                    ),
                    extra={"label_version": label_version, "source_gsd_m": source_gsd_m},
                )
            )
    if not records:
        raise ValueError(f"Agriculture-Vision conversion produced no labelled tiles under {root}")
    write_manifest(records, out_dir, sources=["agriculture_vision"])
    return records
