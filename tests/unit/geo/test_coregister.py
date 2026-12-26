"""Coregistration test with a known 2.5 m shift and 1 degree rotation."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import rasterio
from scipy import ndimage

from agridrone.geo.coregister import coregister
from agridrone.mock.synthetic.scene import generate_scene


def _shifted_copy(path: Path, output: Path, shift_px: float, angle_deg: float) -> None:
    with rasterio.open(path) as source:
        data = source.read()
        profile = source.profile.copy()
    angle = math.radians(angle_deg)
    rotation = np.array(
        [
            [math.cos(angle), -math.sin(angle)],
            [math.sin(angle), math.cos(angle)],
        ],
        dtype=np.float64,
    )
    center = np.array([data.shape[1] / 2.0, data.shape[2] / 2.0])
    offset = center - rotation @ center
    offset[1] += shift_px
    shifted = np.stack(
        [
            ndimage.affine_transform(
                band.astype(np.float32),
                matrix=rotation,
                offset=offset,
                output_shape=band.shape,
                order=1,
                mode="constant",
                cval=0.0,
            )
            for band in data
        ]
    ).astype(data.dtype)
    with rasterio.open(output, "w", **profile) as dataset:
        dataset.write(shifted)


def test_coregister_recovers_shift_and_rotation(tmp_path: Path) -> None:
    scene = generate_scene("tiny", 81, tmp_path / "scene", overwrite=True)
    reference = scene.files["orthophoto"]
    source = tmp_path / "source.tif"
    with rasterio.open(reference) as dataset:
        pixel_m = abs(dataset.transform.a)
    _shifted_copy(reference, source, shift_px=2.5 / pixel_m, angle_deg=1.0)

    result = coregister(source, reference, out_path=tmp_path / "aligned.tif")
    assert result.aligned_path.is_file()
    assert result.matches >= 6
    assert result.inliers >= 4
    assert result.error_m < 0.2
