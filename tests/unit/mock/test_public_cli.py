"""CLI tests for public dataset listing and manual manifests."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from agridrone.cli import app

runner = CliRunner()


def test_datasets_command_lists_registry() -> None:
    result = runner.invoke(app, ["mock", "datasets"])

    assert result.exit_code == 0, result.output
    for key in ("odm_brighton_beach", "agriculture_vision", "cropandweed"):
        assert key in result.output


def test_manual_download_writes_manifest(tmp_path: Path) -> None:
    out = tmp_path / "agriculture_vision"
    result = runner.invoke(
        app,
        ["mock", "download", "--dataset", "agriculture_vision", "--out", str(out)],
    )

    assert result.exit_code == 0, result.output
    manifest = json.loads((out / "MANIFEST.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "manual"
    assert manifest["access"] == "manual"
    assert "non-commercial" in manifest["license"]
