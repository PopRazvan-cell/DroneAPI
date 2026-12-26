"""Shared synthetic raster fixtures for geo tests."""

from __future__ import annotations

import pytest

from agridrone.mock.synthetic.scene import SceneResult, generate_scene


@pytest.fixture(scope="session")
def water_scene(tmp_path_factory: pytest.TempPathFactory) -> SceneResult:
    return generate_scene("water", 42, tmp_path_factory.mktemp("water_scene"), overwrite=True)
