"""COG structure, CRS and class-code tests."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.enums import ColorInterp
from rio_cogeo.cogeo import cog_validate

from agridrone.mock.synthetic.scene import generate_scene


@pytest.fixture(scope="module")
def tiny_scene(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    result = generate_scene("tiny", 3, tmp_path_factory.mktemp("tiny_cog"), overwrite=True)
    return {key: path for key, path in result.files.items()}


def test_all_rasters_are_valid_cogs(tiny_scene: dict[str, Path]) -> None:
    for key in ("orthophoto", "dsm", "dsm_dry", "truth_mask"):
        valid, errors, _ = cog_validate(tiny_scene[key])
        assert valid, f"{key}: {errors}"


def test_orthophoto_metadata(tiny_scene: dict[str, Path]) -> None:
    with rasterio.open(tiny_scene["orthophoto"]) as dataset:
        assert dataset.crs is not None
        assert dataset.crs.to_epsg() == 32635
        assert dataset.count == 3
        assert dataset.dtypes == ("uint8", "uint8", "uint8")
        assert dataset.colorinterp == (
            ColorInterp.red,
            ColorInterp.green,
            ColorInterp.blue,
        )
        assert dataset.overviews(1)


def test_truth_mask_classes_and_nodata(tiny_scene: dict[str, Path]) -> None:
    with rasterio.open(tiny_scene["truth_mask"]) as dataset:
        mask = dataset.read(1)
        assert dataset.crs is not None
        assert dataset.crs.to_epsg() == 32635
        assert dataset.nodata == 0
        assert dataset.dtypes == ("uint8",)
        assert set(np.unique(mask)).issubset({0, 1, 2, 3, 4, 5})


def test_dsm_nodata(tiny_scene: dict[str, Path]) -> None:
    with rasterio.open(tiny_scene["dsm"]) as dataset:
        assert dataset.nodata == -9999.0
        assert dataset.dtypes == ("float32",)
