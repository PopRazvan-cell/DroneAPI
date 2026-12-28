"""Shared generated scenes for gap-analyzer tests."""

from __future__ import annotations

import pytest

from agridrone.mock.synthetic.scene import SceneResult, generate_scene


@pytest.fixture(scope="session")
def rows_scene(tmp_path_factory: pytest.TempPathFactory) -> SceneResult:
    return generate_scene("gaps_rows", 7, tmp_path_factory.mktemp("gaps_rows"), overwrite=True)


@pytest.fixture(scope="session")
def dense_scene(tmp_path_factory: pytest.TempPathFactory) -> SceneResult:
    return generate_scene("gaps_dense", 3, tmp_path_factory.mktemp("gaps_dense"), overwrite=True)
