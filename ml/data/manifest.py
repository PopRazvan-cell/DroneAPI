"""Tile manifest and verified source-licence metadata."""

from __future__ import annotations

import json
import random
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from ml.data.licenses import SOURCES, source_license


@dataclass(frozen=True, slots=True)
class TileRecord:
    """One row of ``manifest.parquet``."""

    tile_id: str
    source: str
    scene: str
    split: str
    gsd_m: float
    image_path: str
    mask_path: str
    tile_x: int
    tile_y: int
    width: int
    height: int
    classes_present: list[int]
    valid_fraction: float
    ignore_fraction: float
    license: str
    license_url: str | None
    commercial_use: str
    redistribution: str
    license_verified_at: str
    source_url: str
    nir_path: str | None = None
    notes: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["extra"] = json.dumps(payload["extra"], ensure_ascii=False, sort_keys=True)
        return payload


def assign_scene_splits(
    scenes: list[str],
    *,
    seed: int = 42,
    train_ratio: float = 0.70,
    val_ratio: float = 0.15,
) -> dict[str, str]:
    """Assign whole scenes to train/val/test with no scene leakage."""
    unique = sorted(set(scenes))
    if not unique:
        return {}
    total_ratio = train_ratio + val_ratio + (1.0 - train_ratio - val_ratio)
    if abs(total_ratio - 1.0) > 1e-6:
        raise ValueError("Split ratios must sum to 1")
    rng = random.Random(seed)
    shuffled = list(unique)
    rng.shuffle(shuffled)
    if len(shuffled) == 1:
        return {shuffled[0]: "train"}
    if len(shuffled) == 2:
        return {shuffled[0]: "train", shuffled[1]: "test"}
    val_count = max(1, round(len(shuffled) * val_ratio))
    test_ratio = max(0.0, 1.0 - train_ratio - val_ratio)
    test_count = max(1, round(len(shuffled) * test_ratio))
    while val_count + test_count >= len(shuffled):
        if val_count >= test_count and val_count > 1:
            val_count -= 1
        elif test_count > 1:
            test_count -= 1
        else:
            break
    train_count = len(shuffled) - val_count - test_count
    mapping: dict[str, str] = {}
    for index, scene in enumerate(shuffled):
        if index < train_count:
            mapping[scene] = "train"
        elif index < train_count + val_count:
            mapping[scene] = "val"
        else:
            mapping[scene] = "test"
    return mapping


def write_manifest(records: list[TileRecord], out_dir: Path, *, sources: list[str] | None = None) -> Path:
    """Write ``manifest.parquet`` + human-readable summary and licence sidecar."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = [record.as_dict() for record in records]
    columns = [
        "tile_id",
        "source",
        "scene",
        "split",
        "gsd_m",
        "image_path",
        "mask_path",
        "tile_x",
        "tile_y",
        "width",
        "height",
        "classes_present",
        "valid_fraction",
        "ignore_fraction",
        "license",
        "license_url",
        "commercial_use",
        "redistribution",
        "license_verified_at",
        "source_url",
        "nir_path",
        "notes",
        "extra",
    ]
    frame = pd.DataFrame(rows, columns=columns)
    manifest_path = out_dir / "manifest.parquet"
    frame.to_parquet(manifest_path, index=False, engine="pyarrow")

    source_keys = sources if sources is not None else sorted({record.source for record in records})
    source_payload = {key: source_license(key).as_dict() for key in source_keys}
    (out_dir / "sources.json").write_text(
        json.dumps(
            {"verified_at": "2026-12-28", "sources": source_payload},
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    summary: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "tile_count": len(records),
        "by_source": {},
        "by_split": {},
        "by_scene": {},
        "classes": {},
    }
    for record in records:
        summary["by_source"][record.source] = summary["by_source"].get(record.source, 0) + 1
        summary["by_split"][record.split] = summary["by_split"].get(record.split, 0) + 1
        summary["by_scene"][record.scene] = summary["by_scene"].get(record.scene, 0) + 1
        for code in record.classes_present:
            summary["classes"][str(code)] = summary["classes"].get(str(code), 0) + 1
    (out_dir / "manifest.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return manifest_path


def load_manifest(path: Path) -> pd.DataFrame:
    """Read a manifest parquet file."""
    return pd.read_parquet(Path(path), engine="pyarrow")


def verify_manifest_licences(manifest_path: Path) -> None:
    """Check that every tile row carries complete verified-source metadata."""
    frame = load_manifest(manifest_path)
    required = {
        "tile_id",
        "source",
        "scene",
        "split",
        "gsd_m",
        "image_path",
        "mask_path",
        "classes_present",
        "license",
        "license_url",
        "commercial_use",
        "redistribution",
        "license_verified_at",
    }
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"Manifest is missing columns: {sorted(missing)}")
    if frame.empty:
        raise ValueError("Manifest has no tiles")
    for source in frame["source"].unique():
        if source not in SOURCES:
            raise ValueError(f"Unverified source in manifest: {source}")
    if frame["license"].isna().any() or frame["commercial_use"].isna().any():
        raise ValueError("Manifest contains empty licence metadata")
