"""Public dataset registry, manifest and archive tests."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from agridrone.mock.public.datasets import DATASETS, DatasetSpec, get_dataset
from agridrone.mock.public.download import (
    DownloadError,
    download_dataset,
    extract_archive,
)


def test_registry_has_expected_datasets() -> None:
    assert {"odm_brighton_beach", "odm_aukerman", "agriculture_vision"}.issubset(DATASETS)
    brighton = get_dataset("odm_brighton_beach")
    assert brighton.access == "automatic"
    assert brighton.license == "BSD-2-Clause"
    assert brighton.license_url
    assert brighton.commercial_use == "allowed"


def test_manual_dataset_writes_manifest(tmp_path: Path) -> None:
    spec = get_dataset("agriculture_vision")
    result = download_dataset(spec, tmp_path / "agriculture_vision")

    assert result.downloaded is False
    assert result.manifest["status"] == "manual"
    assert result.manifest["files"] == []
    assert result.manifest["license_url"]
    assert result.out_dir.is_dir()
    assert json.loads(result.manifest_path.read_text(encoding="utf-8"))["dataset"] == spec.key


def test_automatic_download_and_extract_from_local_zip(tmp_path: Path) -> None:
    source = tmp_path / "source.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("payload/images/a.jpg", b"image-a")
        archive.writestr("payload/README.txt", b"readme")
        archive.writestr("payload/nested/b.bin", b"binary")

    spec = DatasetSpec(
        key="fixture",
        name="Fixture dataset",
        category="test",
        access="automatic",
        source_url=source.as_uri(),
        homepage=str(source),
        license="CC0-1.0",
        license_url=None,
        commercial_use="allowed",
        approx_size_mb=0.001,
        notes="fixture",
    )
    result = download_dataset(spec, tmp_path / "fixture")

    assert result.downloaded is True
    assert result.manifest["status"] == "downloaded"
    assert result.manifest["file_count"] == 3
    assert result.manifest["archive_sha256"]
    assert (result.out_dir / "images" / "a.jpg").read_bytes() == b"image-a"
    assert (result.out_dir / "README.txt").is_file()
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert {entry["path"] for entry in manifest["files"]} == {
        "images/a.jpg",
        "README.txt",
        "nested/b.bin",
    }


def test_extract_rejects_path_traversal(tmp_path: Path) -> None:
    source = tmp_path / "evil.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("../evil.txt", b"bad")

    with pytest.raises(DownloadError, match="Unsafe archive member"):
        extract_archive(source, tmp_path / "out")
