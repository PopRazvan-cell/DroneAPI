"""Unit tests for the NodeODM engine (no live NodeODM required)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar
from uuid import uuid4

import pytest
from pyodm.exceptions import TaskFailedError

from agridrone.mock.synthetic.scene import generate_scene
from agridrone.photogrammetry import nodeodm
from agridrone.photogrammetry.nodeodm import NodeOdmEngine
from agridrone.photogrammetry.types import OdmOptions, PhotogrammetryError


class FakeTask:
    def __init__(self, scene_dir: Path, *, fail: bool = False) -> None:
        self.scene_dir = scene_dir
        self.fail = fail
        self.uuid = "fake-task"
        self.created = False

    def info(self) -> SimpleNamespace:
        return SimpleNamespace(
            status="completed",
            progress=100,
            images_count=3,
            processing_time=1234,
            last_error="not enough images" if self.fail else "",
        )

    def wait_for_completion(self, status_callback=None, interval=3) -> None:
        if status_callback is not None:
            status_callback(self.info())
        if self.fail:
            raise TaskFailedError("task failed")

    def download_assets(self, destination: str) -> str:
        root = Path(destination)
        ortho = root / "odm_orthophoto" / "odm_orthophoto.tif"
        dsm = root / "odm_dem" / "dsm.tif"
        dtm = root / "odm_dem" / "dtm.tif"
        ortho.parent.mkdir(parents=True)
        dsm.parent.mkdir(parents=True)
        import shutil

        shutil.copyfile(self.scene_dir / "orthophoto.cog.tif", ortho)
        shutil.copyfile(self.scene_dir / "dsm.cog.tif", dsm)
        shutil.copyfile(self.scene_dir / "dsm_dry.cog.tif", dtm)
        return destination


class FakeNode:
    created_options: ClassVar[dict[str, object]] = {}
    created_files: ClassVar[list[str]] = []
    task: ClassVar[FakeTask | None] = None

    @classmethod
    def from_url(cls, url: str, timeout: int = 30) -> FakeNode:
        return cls()

    def create_task(self, files, options, **kwargs) -> FakeTask:
        assert self.task is not None
        type(self).created_options = dict(options)
        type(self).created_files = list(files)
        return self.task


def test_nodeodm_engine_creates_task_and_downloads_cogs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene = generate_scene("tiny", 61, tmp_path / "scene", overwrite=True)
    FakeNode.task = FakeTask(scene.out_dir)
    monkeypatch.setattr(nodeodm, "Node", FakeNode)
    images = []
    for index in range(3):
        image = tmp_path / f"img{index}.jpg"
        image.write_bytes(b"fake")
        images.append(image)

    result = NodeOdmEngine("http://nodeodm:3000").process(
        uuid4(),
        images,
        None,
        OdmOptions(rolling_shutter=True, fast_orthophoto=True),
        tmp_path / "out",
    )

    assert FakeNode.created_options["dsm"] is True
    assert FakeNode.created_options["dtm"] is True
    assert FakeNode.created_options["rolling-shutter"] is True
    assert FakeNode.created_options["fast-orthophoto"] is True
    assert len(FakeNode.created_files) == 3
    assert result.ortho_path.is_file()
    assert result.dsm_path is not None and result.dsm_path.is_file()
    assert result.dtm_path is not None and result.dtm_path.is_file()
    assert result.report["engine"] == "nodeodm"
    assert result.report["task_uuid"] == "fake-task"


def test_nodeodm_engine_requires_overlap(tmp_path: Path) -> None:
    with pytest.raises(PhotogrammetryError, match="at least 3"):
        NodeOdmEngine("http://nodeodm:3000").process(
            uuid4(), [tmp_path / "one.jpg"], None, OdmOptions(), tmp_path / "out"
        )


def test_nodeodm_engine_reports_task_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scene = generate_scene("tiny", 62, tmp_path / "scene", overwrite=True)
    FakeNode.task = FakeTask(scene.out_dir, fail=True)
    monkeypatch.setattr(nodeodm, "Node", FakeNode)
    images = [tmp_path / f"img{index}.jpg" for index in range(3)]
    for image in images:
        image.write_bytes(b"fake")

    with pytest.raises(PhotogrammetryError, match="not enough images"):
        NodeOdmEngine("http://nodeodm:3000").process(uuid4(), images, None, OdmOptions(), tmp_path / "out")
