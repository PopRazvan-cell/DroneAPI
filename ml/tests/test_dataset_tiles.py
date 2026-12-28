"""Step 09 dataset converter, manifest and licence tests."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import rasterio
from agridrone.mock.synthetic.scene import generate_scene
from PIL import Image
from rasterio.transform import from_origin

from ml.data.agriculture_vision import (
    convert_agriculture_vision_dataset,
    decode_agriculture_vision_binary_labels,
    decode_agriculture_vision_combined_label,
)
from ml.data.dronedeploy import convert_dronedeploy_dataset, decode_dronedeploy_label
from ml.data.licenses import SOURCES, source_license
from ml.data.manifest import assign_scene_splits, verify_manifest_licences
from ml.data.synthetic import convert_synthetic_dataset
from ml.data.tiles import IGNORE_CODE, TRAIN_MASK_CODES, resample_to_gsd
from ml.data.visualize import make_example_mosaic


def _tiny_scene(tmp_path: Path) -> Path:
    scene = generate_scene("tiny", 1, tmp_path / "tiny_s1", overwrite=True)
    return Path(scene.out_dir)


def test_synthetic_converter_tiles_manifest_and_split(tmp_path: Path) -> None:
    scene_dir = _tiny_scene(tmp_path)
    out_dir = tmp_path / "converted"
    records = convert_synthetic_dataset(scene_dir, out_dir, overwrite=True)
    assert records
    frame = pd.read_parquet(out_dir / "manifest.parquet", engine="pyarrow")
    assert len(frame) == len(records)
    required = {"tile_id", "source", "scene", "split", "gsd_m", "classes_present", "license"}
    assert required <= set(frame.columns)
    assert set(frame["split"]) == {"train"}
    assert frame["license_verified_at"].notna().all()
    verify_manifest_licences(out_dir / "manifest.parquet")

    # Tile alignment and mask codes.
    for _, row in frame.iterrows():
        image = np.asarray(Image.open(out_dir / row["image_path"]))
        mask = np.asarray(Image.open(out_dir / row["mask_path"]))
        assert image.shape == (512, 512, 3)
        assert mask.shape == (512, 512)
        assert mask.dtype == np.uint8
        assert set(np.unique(mask)) <= TRAIN_MASK_CODES
        # Tiny scene has a gap overlay and all expected classes.
        assert 6 in set(row["classes_present"])
        # In this scene the parcel covers the whole 512x512 frame.
        assert (mask != IGNORE_CODE).any()
    assert (out_dir / "sources.json").is_file()
    assert (out_dir / "manifest.json").is_file()


def test_synthetic_conversion_respects_target_gsd(tmp_path: Path) -> None:
    scene_dir = _tiny_scene(tmp_path)
    out_dir = tmp_path / "converted_coarse"
    records = convert_synthetic_dataset(scene_dir, out_dir, target_gsd_m=0.10, tile_size=256, overwrite=True)
    assert records
    assert all(record.gsd_m == pytest.approx(0.10) for record in records)
    # 512 px at 5 cm -> 256 px at 10 cm, so a 256 tile is exactly one tile.
    assert len(records) == 1
    assert records[0].classes_present


def test_resample_mask_uses_nearest_and_preserves_ignore() -> None:
    image = np.zeros((16, 16, 3), dtype=np.uint8)
    mask = np.full((16, 16), IGNORE_CODE, dtype=np.uint8)
    mask[4:12, 4:12] = 2
    mask[6:8, 6:8] = 3
    out_image, out_mask, _, gsd = resample_to_gsd(image, mask, 0.05, 0.10)
    assert gsd == 0.10
    assert out_image.shape == (8, 8, 3)
    assert set(np.unique(out_mask)) <= {2, 3, IGNORE_CODE}
    assert (out_mask == IGNORE_CODE).sum() > 0


def test_manifest_split_never_splits_one_scene() -> None:
    mappings = assign_scene_splits([f"scene_{i}" for i in range(20)], seed=42)
    assert set(mappings.values()) == {"train", "val", "test"}
    assert len(mappings) == 20
    # Same input -> deterministic map; each scene appears exactly once.
    assert mappings == assign_scene_splits([f"scene_{i}" for i in range(20)], seed=42)
    assert len(set(mappings)) == len(mappings)


def _write_rgb(path: Path, array: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=array.shape[0],
        width=array.shape[1],
        count=3,
        dtype="uint8",
        crs="EPSG:32635",
        transform=from_origin(500_000, 5_000_000, 0.1, 0.1),
    ) as dataset:
        dataset.write(array.transpose(2, 0, 1))


def test_dronedeploy_color_mapping_and_conversion(tmp_path: Path) -> None:
    # Exact RGB label colours from upstream BGR palette reversed to RGB.
    label = np.zeros((512, 512, 3), dtype=np.uint8)
    label[:] = (255, 255, 255)  # ground -> soil 1
    label[0:100, 0:100] = (60, 180, 75)  # vegetation -> 2
    label[100:150, 0:80] = (245, 130, 48)  # water -> 3
    label[200:220, 200:220] = (230, 25, 75)  # building -> other 7
    label[300:304, 300:304] = (255, 0, 255)  # ignore -> 255
    decoded = decode_dronedeploy_label(label)
    assert decoded[10, 10] == 2
    assert decoded[120, 20] == 3
    assert decoded[210, 210] == 7
    assert decoded[301, 301] == IGNORE_CODE
    assert decoded[500, 500] == 1

    root = tmp_path / "dd"
    image = np.full((512, 512, 3), [100, 120, 80], dtype=np.uint8)
    _write_rgb(root / "images" / "sceneA-ortho.tif", image)
    (root / "labels").mkdir(parents=True)
    Image.fromarray(label, mode="RGB").save(root / "labels" / "sceneA-label.png")
    out = tmp_path / "dd_out"
    records = convert_dronedeploy_dataset(root, out, overwrite=True)
    assert len(records) == 1
    row = records[0]
    assert row.source == "dronedeploy"
    assert row.split == "train"  # deterministic fallback for one scene
    assert set(row.classes_present) == {1, 2, 3, 7}
    assert "No explicit licence" in row.license
    mask = np.asarray(Image.open(out / row.mask_path))
    assert set(np.unique(mask)) <= TRAIN_MASK_CODES
    frame = pd.read_parquet(out / "manifest.parquet", engine="pyarrow")
    assert list(frame["source"]) == ["dronedeploy"]
    assert frame["commercial_use"].iloc[0] == "unknown"


def test_agriculture_vision_binary_and_combined_mapping(tmp_path: Path) -> None:
    water = np.zeros((512, 512), dtype=np.uint8)
    skips = np.zeros((512, 512), dtype=np.uint8)
    weeds = np.zeros((512, 512), dtype=np.uint8)
    water[10:40, 10:40] = 255
    skips[50:70, 50:70] = 255
    weeds[80:100, 80:100] = 255
    codes = decode_agriculture_vision_binary_labels(
        {"standing_water": water, "planter_skip": skips, "weed_cluster": weeds}
    )
    assert set(np.unique(codes)) == {IGNORE_CODE, 3, 5, 6}
    assert codes[20, 20] == 3 and codes[60, 60] == 6 and codes[90, 90] == 5

    combined_2020 = np.zeros((4, 4), dtype=np.uint8)
    combined_2020[0, 0], combined_2020[1, 1], combined_2020[2, 2] = 3, 4, 6
    decoded = decode_agriculture_vision_combined_label(combined_2020, label_version="2020")
    assert decoded[0, 0] == 6 and decoded[1, 1] == 3 and decoded[2, 2] == 5
    combined_2021 = np.zeros((4, 4), dtype=np.uint8)
    combined_2021[0, 0], combined_2021[1, 1], combined_2021[2, 2] = 5, 6, 8
    decoded21 = decode_agriculture_vision_combined_label(combined_2021, label_version="2021")
    assert decoded21[0, 0] == 6 and decoded21[1, 1] == 3 and decoded21[2, 2] == 5

    # Build a minimal official-style training tile with binary pattern masks + NIR.
    root = tmp_path / "av"
    split = root / "train"
    (split / "images" / "rgb").mkdir(parents=True)
    (split / "images" / "nir").mkdir(parents=True)
    (split / "labels" / "standing_water").mkdir(parents=True)
    (split / "labels" / "planter_skip").mkdir(parents=True)
    (split / "labels" / "weed_cluster").mkdir(parents=True)
    (split / "masks").mkdir(parents=True)
    rgb = np.full((512, 512, 3), [80, 120, 60], dtype=np.uint8)
    Image.fromarray(rgb, mode="RGB").save(split / "images" / "rgb" / "FIELD1_0-0-512-512.jpg")
    Image.fromarray(np.full((512, 512), 100, dtype=np.uint8), mode="L").save(
        split / "images" / "nir" / "FIELD1_0-0-512-512.png"
    )
    valid = np.full((512, 512), 255, dtype=np.uint8)
    valid[0:5, :] = 0
    Image.fromarray(valid, mode="L").save(split / "masks" / "FIELD1_0-0-512-512.png")
    for name, mask in (("standing_water", water), ("planter_skip", skips), ("weed_cluster", weeds)):
        Image.fromarray(mask, mode="L").save(split / "labels" / name / "FIELD1_0-0-512-512.png")
    out = tmp_path / "av_out"
    records = convert_agriculture_vision_dataset(root, out, overwrite=True)
    assert len(records) == 1
    record = records[0]
    assert record.split == "train"
    assert record.scene == "FIELD1"
    assert set(record.classes_present) == {3, 5, 6}
    assert record.nir_path == "nir/" + record.tile_id + ".png"
    mask = np.asarray(Image.open(out / record.mask_path))
    assert mask[0, 0] == IGNORE_CODE  # invalid mask row
    assert mask[20, 20] == 3 and mask[60, 60] == 6 and mask[90, 90] == 5
    assert "non-commercial" in record.license.lower()
    assert record.redistribution == "not_allowed"


def test_licence_metadata_is_verified_and_explicit() -> None:
    assert {"synthetic", "dronedeploy", "agriculture_vision", "odm_brighton_beach"} <= set(SOURCES)
    dd = source_license("dronedeploy")
    assert dd.commercial_use == "unknown"
    assert "no explicit licence" in dd.license.lower()
    assert dd.evidence
    av = source_license("agriculture_vision")
    assert av.commercial_use == "not_allowed"
    assert av.redistribution == "not_allowed"
    assert "non-commercial" in av.license.lower()
    assert source_license("synthetic").commercial_use == "allowed"


def test_visual_mosaic_creates_20_examples(tmp_path: Path) -> None:
    scene_dir = _tiny_scene(tmp_path)
    converted = tmp_path / "converted"
    convert_synthetic_dataset(scene_dir, converted, tile_size=128, overwrite=True)
    out = make_example_mosaic(converted, tmp_path / "examples.jpg", count=20, tile_px=64, columns=5)
    assert out.is_file()
    with Image.open(out) as image:
        assert image.size[0] > 0 and image.size[1] > 0
    # Manifest JSON source copy remains consistent.
    payload = json.loads((converted / "sources.json").read_text(encoding="utf-8"))
    assert payload["sources"]["synthetic"]["commercial_use"] == "allowed"
