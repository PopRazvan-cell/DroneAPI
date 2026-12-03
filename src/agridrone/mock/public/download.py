"""Download, extract and manifest public datasets."""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import tarfile
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from agridrone.mock.public.datasets import DatasetSpec

logger = logging.getLogger(__name__)

USER_AGENT = "agridrone-mock-downloader/0.1 (+https://github.com/PopRazvan-cell/DroneAPI)"
CHUNK_SIZE = 1024 * 1024


class DownloadError(RuntimeError):
    """Raised when a public dataset cannot be downloaded or extracted."""


@dataclass(frozen=True, slots=True)
class DatasetResult:
    spec: DatasetSpec
    out_dir: Path
    manifest_path: Path
    manifest: dict[str, Any]
    downloaded: bool


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file_handle:
        for chunk in iter(lambda: file_handle.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_file(url: str, destination: Path, *, force: bool = False) -> Path:
    """Download ``url`` atomically to ``destination``."""
    destination = Path(destination)
    if destination.is_file() and not force:
        return destination
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(destination.name + ".part")
    if partial.exists():
        partial.unlink()
    logger.info("Downloading %s -> %s", url, destination)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=60) as response, partial.open("wb") as handle:
            while True:
                chunk = response.read(CHUNK_SIZE)
                if not chunk:
                    break
                handle.write(chunk)
        partial.replace(destination)
    except Exception as exc:
        partial.unlink(missing_ok=True)
        raise DownloadError(f"Download failed for {url}: {exc}") from exc
    return destination


def _check_member(name: str) -> None:
    path = PurePosixPath(name.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts:
        raise DownloadError(f"Unsafe archive member: {name}")


def extract_archive(archive: Path, destination: Path, *, force: bool = False) -> Path:
    """Extract a zip/tar archive into ``destination`` without path traversal."""
    archive = Path(archive)
    destination = Path(destination)
    staging = destination.parent / f".{destination.name}.extract"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True, exist_ok=True)

    try:
        if zipfile.is_zipfile(archive):
            with zipfile.ZipFile(archive) as zip_file:
                for member in zip_file.infolist():
                    _check_member(member.filename)
                zip_file.extractall(staging)
        elif tarfile.is_tarfile(archive):
            with tarfile.open(archive) as tar_file:
                for member in tar_file.getmembers():
                    _check_member(member.name)
                tar_file.extractall(staging, filter="data")
        else:
            raise DownloadError(f"Unsupported archive format: {archive}")

        entries = list(staging.iterdir())
        source = entries[0] if len(entries) == 1 and entries[0].is_dir() else staging
        if destination.exists():
            if any(destination.iterdir()) and not force:
                raise DownloadError(f"Destination already exists: {destination}")
            shutil.rmtree(destination)
        if source == staging:
            staging.rename(destination)
        else:
            destination.mkdir(parents=True, exist_ok=True)
            for child in source.iterdir():
                shutil.move(str(child), destination / child.name)
            shutil.rmtree(staging)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return destination


def _file_entries(out_dir: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for path in sorted(out_dir.rglob("*")):
        if not path.is_file() or path.name == "MANIFEST.json":
            continue
        entries.append(
            {
                "path": path.relative_to(out_dir).as_posix(),
                "size": path.stat().st_size,
                "sha256": sha256_file(path),
            }
        )
    return entries


def _write_manifest(path: Path, manifest: dict[str, Any]) -> None:
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def download_dataset(
    spec: DatasetSpec,
    out_dir: Path,
    *,
    force: bool = False,
) -> DatasetResult:
    """Download an automatic dataset or create a manifest for manual access."""
    out_dir = Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()) and not force and spec.access == "automatic":
        raise FileExistsError(f"Dataset directory is not empty: {out_dir} (use --force)")

    archive_sha256: str | None = None
    files: list[dict[str, Any]] = []
    downloaded = False

    if spec.access == "automatic":
        archive_suffix = ".zip" if spec.archive_type == "zip" else ".tar.gz"
        archive_path = out_dir.parent / f".{out_dir.name}{archive_suffix}"
        try:
            download_file(spec.source_url, archive_path, force=True)
            archive_sha256 = sha256_file(archive_path)
            extract_archive(archive_path, out_dir, force=force)
            downloaded = True
        finally:
            archive_path.unlink(missing_ok=True)
        files = _file_entries(out_dir)
    else:
        out_dir.mkdir(parents=True, exist_ok=True)

    manifest: dict[str, Any] = {
        "dataset": spec.key,
        "name": spec.name,
        "category": spec.category,
        "status": "downloaded" if downloaded else "manual",
        "access": spec.access,
        "source_url": spec.source_url,
        "homepage": spec.homepage,
        "license": spec.license,
        "license_url": spec.license_url,
        "commercial_use": spec.commercial_use,
        "approx_size_mb": spec.approx_size_mb,
        "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "archive_sha256": archive_sha256,
        "total_bytes": sum(entry["size"] for entry in files),
        "file_count": len(files),
        "files": files,
        "notes": spec.notes,
    }
    manifest_path = out_dir / "MANIFEST.json"
    _write_manifest(manifest_path, manifest)
    return DatasetResult(
        spec=spec,
        out_dir=out_dir,
        manifest_path=manifest_path,
        manifest=manifest,
        downloaded=downloaded,
    )
