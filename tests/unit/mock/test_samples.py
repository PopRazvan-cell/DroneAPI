"""Curated sample media tests (no network)."""

from __future__ import annotations

import json
from pathlib import Path

from agridrone.mock.samples import SAMPLES, SampleSpec, download_samples


def test_sample_registry_has_licences() -> None:
    assert {"video_drone_field", "photo_flooded_field_usda"}.issubset(SAMPLES)
    for spec in SAMPLES.values():
        assert spec.license
        assert spec.license_url.startswith("https://creativecommons.org/")
        assert spec.page_url.startswith("https://commons.wikimedia.org/")


def test_download_samples_from_local_files(tmp_path: Path) -> None:
    first = tmp_path / "first.jpg"
    second = tmp_path / "second.webm"
    first.write_bytes(b"photo")
    second.write_bytes(b"video")
    specs = [
        SampleSpec(
            key="first",
            kind="photo",
            filename="first.jpg",
            title="First",
            author="Tester",
            page_url="https://example.test/first",
            download_url=first.as_uri(),
            license="CC0-1.0",
            license_url="https://creativecommons.org/publicdomain/zero/1.0/",
            description="first",
        ),
        SampleSpec(
            key="second",
            kind="video",
            filename="second.webm",
            title="Second",
            author="Tester",
            page_url="https://example.test/second",
            download_url=second.as_uri(),
            license="CC0-1.0",
            license_url="https://creativecommons.org/publicdomain/zero/1.0/",
            description="second",
        ),
    ]
    out = tmp_path / "samples"
    manifest_path, sources_path = download_samples(out, specs=specs)

    assert (out / "first.jpg").read_bytes() == b"photo"
    assert (out / "second.webm").read_bytes() == b"video"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert len(manifest["samples"]) == 2
    assert all(entry["sha256"] for entry in manifest["samples"])
    sources = sources_path.read_text(encoding="utf-8")
    assert "CC0-1.0" in sources
    assert "first.jpg" in sources
