"""CLI tests for `agridrone mock generate`."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from agridrone.cli import app

runner = CliRunner()


def test_mock_generate_tiny(tmp_path: Path) -> None:
    out = tmp_path / "tiny"
    result = runner.invoke(
        app,
        ["mock", "generate", "--preset", "tiny", "--seed", "9", "--out", str(out)],
    )

    assert result.exit_code == 0, result.output
    scene = json.loads((out / "scene.json").read_text(encoding="utf-8"))
    assert scene["preset"] == "tiny"
    assert scene["seed"] == 9
    assert (out / "truth_mask.cog.tif").is_file()


def test_mock_photos_cli(tmp_path: Path) -> None:
    from agridrone.mock.synthetic.scene import generate_scene

    scene = generate_scene("tiny", 10, tmp_path / "scene", overwrite=True)
    photos_dir = tmp_path / "photos"
    result = runner.invoke(
        app,
        [
            "mock",
            "photos",
            "--scene",
            str(scene.out_dir),
            "--max-photos",
            "1",
            "--out",
            str(photos_dir),
        ],
    )

    assert result.exit_code == 0, result.output
    assert len(list(photos_dir.glob("*.jpg"))) == 1
