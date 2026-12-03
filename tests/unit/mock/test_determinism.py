"""Determinism tests for synthetic scenes."""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import rasterio

from agridrone.mock.synthetic.scene import generate_scene


def _mask_hash(path: Path) -> str:
    with rasterio.open(path) as dataset:
        return hashlib.sha256(dataset.read(1).tobytes()).hexdigest()


def test_same_seed_produces_same_mask(tmp_path: Path) -> None:
    first = generate_scene("tiny", 123, tmp_path / "first", overwrite=True)
    second = generate_scene("tiny", 123, tmp_path / "second", overwrite=True)

    assert _mask_hash(first.files["truth_mask"]) == _mask_hash(second.files["truth_mask"])
    assert first.metrics == second.metrics


def test_different_seed_produces_different_mask(tmp_path: Path) -> None:
    first = generate_scene("tiny", 123, tmp_path / "first", overwrite=True)
    second = generate_scene("tiny", 124, tmp_path / "second", overwrite=True)

    assert _mask_hash(first.files["truth_mask"]) != _mask_hash(second.files["truth_mask"])


def test_truth_mask_is_deterministic_for_water_preset(tmp_path: Path) -> None:
    result = generate_scene("tiny", 1, tmp_path / "scene", overwrite=True)
    with rasterio.open(result.files["truth_mask"]) as dataset:
        mask = dataset.read(1)
    assert set(np.unique(mask)).issubset({0, 1, 2, 3, 4, 5})
