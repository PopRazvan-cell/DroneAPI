"""Tests for the mock photogrammetry engine and scene resolution."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
from rio_cogeo.cogeo import cog_validate

from agridrone.geo.cog import to_cog
from agridrone.mock.synthetic.scene import generate_scene
from agridrone.photogrammetry.mock import MockEngine
from agridrone.photogrammetry.scenes import resolve_scene_dir
from agridrone.photogrammetry.types import OdmOptions, PhotogrammetryError


def _scene(tmp_path: Path) -> Path:
    return generate_scene("tiny", 51, tmp_path / "scene", overwrite=True).out_dir


def test_mock_engine_copies_contract_outputs(tmp_path: Path) -> None:
    scene_dir = _scene(tmp_path)
    out_dir = tmp_path / "out"
    result = MockEngine(scene_dir).process(uuid4(), [], None, OdmOptions(), out_dir)

    assert result.ortho_path == out_dir / "orthophoto.cog.tif"
    assert result.dsm_path == out_dir / "dsm.cog.tif"
    assert result.dtm_path is None
    assert result.crs == "EPSG:32635"
    assert result.gsd_cm == pytest.approx(5.0)
    assert result.footprint is not None
    assert result.footprint["type"] in {"Polygon", "MultiPolygon"}
    assert result.report["engine"] == "mock"
    assert result.report["photos_provided"] == 0
    assert cog_validate(result.ortho_path)[0]
    assert cog_validate(result.dsm_path)[0]


def test_to_cog_produces_valid_cog(tmp_path: Path) -> None:
    scene_dir = _scene(tmp_path)
    destination = to_cog(scene_dir / "orthophoto.cog.tif", tmp_path / "converted.tif")
    assert destination.is_file()
    valid, errors, _ = cog_validate(destination)
    assert valid, errors


def test_mock_engine_rejects_incomplete_scene(tmp_path: Path) -> None:
    with pytest.raises(PhotogrammetryError):
        MockEngine(tmp_path / "missing").process(uuid4(), [], None, OdmOptions(), tmp_path / "out")


def test_scene_resolution_from_notes_and_fallback(tmp_path: Path) -> None:
    scene_dir = _scene(tmp_path)
    notes = f"zbor demo; scene_dir={scene_dir}"
    assert resolve_scene_dir(notes, tmp_path / "synthetic") == scene_dir

    fallback = tmp_path / "synthetic" / "water_s42"
    fallback.mkdir(parents=True)
    (fallback / "orthophoto.cog.tif").touch()
    assert resolve_scene_dir(None, tmp_path / "synthetic") == fallback

    with pytest.raises(PhotogrammetryError):
        resolve_scene_dir(None, tmp_path / "no-scenes")
