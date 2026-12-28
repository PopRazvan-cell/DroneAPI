"""Convert the DroneDeploy segmentation benchmark layout to §5 tiles.

The source label PNG is a BGR colour map (README documents colours in BGR):
  BUILDING (75,25,230), CLUTTER (180,30,145), VEGETATION (75,180,60),
  WATER (48,130,245), GROUND (255,255,255), CAR (200,130,0), IGNORE magenta.
PIL reads RGB, therefore the lookup table below is RGB.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, cast

import numpy as np
from PIL import Image

from ml.data.licenses import source_license
from ml.data.manifest import TileRecord, assign_scene_splits, write_manifest
from ml.data.tiles import (
    IGNORE_CODE,
    TILE_SIZE,
    classes_present,
    iter_tile_windows,
    pad_tile,
    read_rgb_image,
    resample_to_gsd,
    sanitize_id,
)

LOGGER = logging.getLogger(__name__)

# RGB color -> §5 code. Non-agricultural classes become ``other`` (7), not soil.
DRONEDEPLOY_RGB_TO_CODE: dict[tuple[int, int, int], int] = {
    (230, 25, 75): 7,    # BUILDING
    (145, 30, 180): 7,   # CLUTTER
    (60, 180, 75): 2,    # VEGETATION
    (245, 130, 48): 3,   # WATER
    (255, 255, 255): 1,  # GROUND -> soil
    (0, 130, 200): 7,    # CAR
    (255, 0, 255): IGNORE_CODE,  # IGNORE
}
# Index labels produced by the upstream ``color2class`` chip writer.
DRONEDEPLOY_INDEX_TO_CODE: dict[int, int] = {
    0: 7,  # BUILDING
    1: 7,  # CLUTTER
    2: 2,  # VEGETATION
    3: 3,  # WATER
    4: 1,  # GROUND -> soil
    5: 7,  # CAR
    6: IGNORE_CODE,
}


@dataclass(frozen=True, slots=True)
class DroneDeployScene:
    scene: str
    image_path: Path
    label_path: Path
    elevation_path: Path | None = None


def _discover_original(root: Path) -> list[DroneDeployScene]:
    images_dir = root / "images"
    labels_dir = root / "labels"
    if not images_dir.is_dir() or not labels_dir.is_dir():
        return []
    scenes: list[DroneDeployScene] = []
    for image_path in sorted(images_dir.iterdir()):
        if not image_path.is_file() or image_path.suffix.lower() not in {".tif", ".tiff", ".png", ".jpg"}:
            continue
        stem = image_path.stem
        for suffix in ("-ortho", "-orthomosaic", "_ortho"):
            if stem.endswith(suffix):
                stem = stem[: -len(suffix)]
                break
        label_candidates = [
            labels_dir / f"{stem}-label.png",
            labels_dir / f"{stem}.png",
        ]
        label_path = next((path for path in label_candidates if path.is_file()), None)
        if label_path is None:
            continue
        elevation_path = None
        for elevation in (
            root / "elevations" / f"{stem}-elev.tif",
            root / "elevation" / f"{stem}-elev.tif",
            root / "elevation" / f"{stem}-elev.tif",
        ):
            if elevation.is_file():
                elevation_path = elevation
                break
        scenes.append(DroneDeployScene(stem, image_path, label_path, elevation_path))
    return scenes


def _discover_chips(root: Path) -> list[DroneDeployScene]:
    images_dir = root / "image-chips"
    labels_dir = root / "label-chips"
    if not images_dir.is_dir() or not labels_dir.is_dir():
        return []
    scenes: list[DroneDeployScene] = []
    for image_path in sorted(images_dir.iterdir()):
        if not image_path.is_file() or image_path.suffix.lower() not in {".png", ".jpg", ".tif"}:
            continue
        label_path = labels_dir / f"{image_path.stem}.png"
        if label_path.is_file():
            scene = image_path.stem.rsplit("-", 1)[0]
            scenes.append(DroneDeployScene(scene, image_path, label_path))
    return scenes


def discover_dronedeploy_scenes(root: Path) -> list[DroneDeployScene]:
    """Discover either original ortho/label scenes or upstream chips."""
    root = Path(root)
    scenes = _discover_original(root)
    if scenes:
        return scenes
    return _discover_chips(root)


def _label_array(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        if image.mode in {"P", "L"}:
            return np.asarray(image, dtype=np.uint8)
        return np.asarray(image.convert("RGB"), dtype=np.uint8)


def decode_dronedeploy_label(label: np.ndarray) -> np.ndarray:
    """Decode RGB colour or index DroneDeploy label array to §5 class codes."""
    array = np.asarray(label)
    if array.ndim == 2:
        flat = array.astype(np.int64).ravel()
        if not np.all(np.isin(flat, list(DRONEDEPLOY_INDEX_TO_CODE))):
            unknown = sorted(set(int(v) for v in np.unique(flat)) - set(DRONEDEPLOY_INDEX_TO_CODE))
            raise ValueError(f"Unknown DroneDeploy index values: {unknown}")
        mapping = np.zeros(max(DRONEDEPLOY_INDEX_TO_CODE) + 1, dtype=np.uint8)
        for source, target in DRONEDEPLOY_INDEX_TO_CODE.items():
            mapping[source] = target
        return cast(np.ndarray, mapping[array])
    if array.ndim != 3 or array.shape[2] < 3:
        raise ValueError(f"Unsupported DroneDeploy label shape: {array.shape}")
    rgb = array[..., :3].astype(np.uint8)
    packed = (
        rgb[..., 0].astype(np.uint32) << 16
        | rgb[..., 1].astype(np.uint32) << 8
        | rgb[..., 2].astype(np.uint32)
    )
    # Upstream chips encode class index in all three channels (0..6).
    equal_channels = (rgb[..., 0] == rgb[..., 1]) & (rgb[..., 1] == rgb[..., 2])
    if np.all(equal_channels) and int(rgb.max()) <= max(DRONEDEPLOY_INDEX_TO_CODE):
        return decode_dronedeploy_label(rgb[..., 0])
    color_codes = {r << 16 | g << 8 | b: code for (r, g, b), code in DRONEDEPLOY_RGB_TO_CODE.items()}
    unique, inverse = np.unique(packed, return_inverse=True)
    unknown_colors = [int(value) for value in unique if int(value) not in color_codes]
    if unknown_colors:
        pretty = [((v >> 16) & 255, (v >> 8) & 255, v & 255) for v in unknown_colors[:8]]
        raise ValueError(f"Unknown DroneDeploy label RGB colours: {pretty}")
    lookup = np.array([color_codes[int(value)] for value in unique], dtype=np.uint8)
    return lookup[inverse].reshape(rgb.shape[:2])


def _load_split_txt(root: Path) -> dict[str, str]:
    mapping: dict[str, str] = {}
    files = {"train.txt": "train", "valid.txt": "val", "val.txt": "val", "test.txt": "test"}
    for filename, split in files.items():
        path = root / filename
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            stem = Path(line).stem
            scene = stem.rsplit("-", 1)[0] if "-" in stem else stem
            mapping[scene] = split
    return mapping


def _resolve_splits(
    root: Path,
    scenes: list[DroneDeployScene],
    split_map: Mapping[str, str] | Path | None,
    seed: int,
) -> dict[str, str]:
    mapping = _load_split_txt(root)
    if split_map is not None:
        if isinstance(split_map, Path):
            mapping.update(json.loads(split_map.read_text(encoding="utf-8")))
        else:
            mapping.update(split_map)
    known = {scene.scene for scene in scenes}
    normalized = {
        scene: ("val" if split == "valid" else split)
        for scene, split in mapping.items()
        if scene in known and split in {"train", "val", "valid", "test"}
    }
    missing = sorted(known - set(normalized))
    if missing:
        normalized.update(assign_scene_splits(missing, seed=seed))
    return normalized


def convert_dronedeploy_dataset(
    root: Path,
    out_dir: Path,
    *,
    tile_size: int = TILE_SIZE,
    target_gsd_m: float | None = None,
    source_gsd_m: float = 0.10,
    split_map: Mapping[str, str] | Path | None = None,
    split_seed: int = 42,
    min_valid_fraction: float = 0.0,
    overwrite: bool = False,
) -> list[TileRecord]:
    """Convert an authorised local DroneDeploy copy into common tiles.

    The data licence is unverified/unknown; the converter records this in every
    manifest row and never redistributes source pixels outside ``out_dir``.
    """
    root = Path(root)
    out_dir = Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()) and not overwrite:
        raise FileExistsError(f"Output directory is not empty: {out_dir}")
    scenes = discover_dronedeploy_scenes(root)
    if not scenes:
        raise FileNotFoundError(
            f"No DroneDeploy scenes found under {root} (expected images/*-ortho.tif + labels/*-label.png)"
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    splits = _resolve_splits(root, scenes, split_map, split_seed)
    licence = source_license("dronedeploy")
    records: list[TileRecord] = []

    for scene in scenes:
        image = read_rgb_image(scene.image_path)
        mask = decode_dronedeploy_label(_label_array(scene.label_path))
        if image.shape[:2] != mask.shape:
            raise ValueError(f"Image/label shape mismatch for {scene.scene}: {image.shape} vs {mask.shape}")
        image, mask, _, out_gsd = resample_to_gsd(image, mask, source_gsd_m, target_gsd_m)
        height, width = mask.shape
        for window in iter_tile_windows(height, width, tile_size):
            tile_image, tile_mask, _ = pad_tile(image, mask, window, tile_size)
            valid_fraction = float(np.mean(tile_mask != IGNORE_CODE))
            if valid_fraction == 0.0 or valid_fraction < min_valid_fraction:
                continue
            tile_id = f"dronedeploy_{sanitize_id(scene.scene)}_r{window.row:04d}_c{window.col:04d}"
            image_rel = f"images/{tile_id}.png"
            mask_rel = f"masks/{tile_id}.png"
            (out_dir / "images").mkdir(parents=True, exist_ok=True)
            (out_dir / "masks").mkdir(parents=True, exist_ok=True)
            Image.fromarray(tile_image, mode="RGB").save(out_dir / image_rel)
            Image.fromarray(tile_mask, mode="L").save(out_dir / mask_rel)
            records.append(
                TileRecord(
                    tile_id=tile_id,
                    source="dronedeploy",
                    scene=scene.scene,
                    split=splits[scene.scene],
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
                    notes=(
                        "Colour label mapped to §5; BUILDING/CLUTTER/CAR->other; "
                        "IGNORE->255; licence not explicit (confirm permission before use)."
                    ),
                    extra={"has_elevation": scene.elevation_path is not None, "source_gsd_m": source_gsd_m},
                )
            )
    write_manifest(records, out_dir, sources=["dronedeploy"])
    return records
