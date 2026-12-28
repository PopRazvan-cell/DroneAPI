"""Convert deterministic synthetic scenes (step 02A) to common 512px tiles."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np
import rasterio
from rasterio.features import rasterize
from shapely.geometry import mapping, shape

from agridrone.geo.crs import transform_geometry
from ml.data.licenses import source_license
from ml.data.manifest import TileRecord, assign_scene_splits, write_manifest
from ml.data.tiles import (
    IGNORE_CODE,
    TILE_SIZE,
    assert_valid_mask,
    classes_present,
    iter_tile_windows,
    pad_tile,
    resample_to_gsd,
    sanitize_id,
)

LOGGER = logging.getLogger(__name__)


def discover_synthetic_scenes(data_dir: Path) -> list[Path]:
    """Find scene folders containing an orthophoto and a truth mask."""
    root = Path(data_dir)
    if (root / "orthophoto.cog.tif").is_file() and (root / "truth_mask.cog.tif").is_file():
        return [root]
    scenes: list[Path] = []
    for child in sorted(root.iterdir()):
        if child.is_dir() and (child / "orthophoto.cog.tif").is_file() and (
            child / "truth_mask.cog.tif"
        ).is_file():
            scenes.append(child)
    return scenes


def _read_synthetic_scene(scene_dir: Path, include_gap: bool) -> tuple[np.ndarray, np.ndarray, float]:
    ortho_path = scene_dir / "orthophoto.cog.tif"
    truth_path = scene_dir / "truth_mask.cog.tif"
    with rasterio.open(ortho_path) as ortho_ds, rasterio.open(truth_path) as truth_ds:
        if ortho_ds.shape != truth_ds.shape:
            raise ValueError(f"Shape mismatch in {scene_dir}: {ortho_ds.shape} vs {truth_ds.shape}")
        if ortho_ds.crs != truth_ds.crs:
            raise ValueError(f"CRS mismatch in {scene_dir}")
        image = ortho_ds.read([1, 2, 3]).transpose(1, 2, 0).astype(np.uint8)
        truth = truth_ds.read(1).astype(np.uint8)
        gsd_m = float(abs(ortho_ds.transform.a))
        gap_path = scene_dir / "truth_gaps.geojson"
        if include_gap and gap_path.is_file():
            payload = json.loads(gap_path.read_text(encoding="utf-8"))
            geometries = []
            for feature in payload.get("features", []):
                geometry = shape(feature["geometry"])
                geometry = transform_geometry(geometry, "EPSG:4326", ortho_ds.crs)
                geometries.append((mapping(geometry), 1))
            gap_mask = rasterize(
                geometries,
                out_shape=(ortho_ds.height, ortho_ds.width),
                transform=ortho_ds.transform,
                fill=0,
                dtype="uint8",
            ).astype(bool)
            # Gap is an output overlay in contract §5, never outside the parcel.
            truth[(truth > 0) & gap_mask] = 6
    # 0 = nodata outside parcel in the COG; training must ignore it, not learn
    # a bogus "nodata" class.
    truth[truth == 0] = IGNORE_CODE
    assert_valid_mask(truth)
    return image, truth, gsd_m


def convert_synthetic_dataset(
    data_dir: Path,
    out_dir: Path,
    *,
    tile_size: int = TILE_SIZE,
    target_gsd_m: float | None = None,
    include_gap: bool = True,
    split_seed: int = 42,
    min_valid_fraction: float = 0.0,
    overwrite: bool = False,
) -> list[TileRecord]:
    """Convert all synthetic scenes under ``data_dir`` into common tiles."""
    data_dir = Path(data_dir)
    out_dir = Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()) and not overwrite:
        raise FileExistsError(f"Output directory is not empty: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)
    scenes = discover_synthetic_scenes(data_dir)
    if not scenes:
        raise FileNotFoundError(f"No synthetic scenes found under {data_dir}")
    splits = assign_scene_splits([scene.name for scene in scenes], seed=split_seed)
    licence = source_license("synthetic")
    records: list[TileRecord] = []

    for scene_dir in scenes:
        image, mask, source_gsd = _read_synthetic_scene(scene_dir, include_gap=include_gap)
        image, mask, _, out_gsd = resample_to_gsd(image, mask, source_gsd, target_gsd_m)
        scene_id = scene_dir.name
        split = splits[scene_id]
        height, width = mask.shape
        for window in iter_tile_windows(height, width, tile_size):
            tile_image, tile_mask, _ = pad_tile(image, mask, window, tile_size)
            valid_fraction = float(np.mean(tile_mask != IGNORE_CODE))
            if valid_fraction == 0.0 or valid_fraction < min_valid_fraction:
                continue
            tile_id = f"synthetic_{sanitize_id(scene_id)}_r{window.row:04d}_c{window.col:04d}"
            image_rel = f"images/{tile_id}.png"
            mask_rel = f"masks/{tile_id}.png"
            (out_dir / "images").mkdir(parents=True, exist_ok=True)
            (out_dir / "masks").mkdir(parents=True, exist_ok=True)
            from PIL import Image

            Image.fromarray(tile_image, mode="RGB").save(out_dir / image_rel)
            Image.fromarray(tile_mask, mode="L").save(out_dir / mask_rel)
            records.append(
                TileRecord(
                    tile_id=tile_id,
                    source="synthetic",
                    scene=scene_id,
                    split=split,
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
                    notes="Synthetic scene; gap overlay (code 6) rasterized from truth_gaps.geojson",
                    extra={"source_gsd_m": source_gsd, "include_gap": include_gap},
                )
            )
        LOGGER.info("Converted synthetic scene %s: %d tiles", scene_id, sum(1 for r in records if r.scene == scene_id))
    write_manifest(records, out_dir, sources=["synthetic"])
    return records
