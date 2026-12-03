"""Curated free-licence samples for the gallery and video ingestion tests."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agridrone.mock.public.download import download_file, sha256_file


@dataclass(frozen=True, slots=True)
class SampleSpec:
    key: str
    kind: str
    filename: str
    title: str
    author: str
    page_url: str
    download_url: str
    license: str
    license_url: str
    description: str


SAMPLES: dict[str, SampleSpec] = {
    "video_drone_field": SampleSpec(
        key="video_drone_field",
        kind="video",
        filename="drone_field_estonia.webm",
        title="Drone video of combine harvester and tractor on a field",
        author="Sillerkiil",
        page_url=(
            "https://commons.wikimedia.org/wiki/File:Drone_video_of_combine_harvester_and_"
            "tractor_on_a_field_in_J%C3%B5gevamaa,_Estonia_(July_2022).webm"
        ),
        download_url=(
            "https://commons.wikimedia.org/wiki/Special:FilePath/"
            "Drone_video_of_combine_harvester_and_tractor_on_a_field_in_"
            "J%C3%B5gevamaa%2C_Estonia_%28July_2022%29.webm"
        ),
        license="CC BY-SA 4.0",
        license_url="https://creativecommons.org/licenses/by-sa/4.0/",
        description="Aerial video over an agricultural field in Jõgevamaa, Estonia.",
    ),
    "photo_flooded_field_usda": SampleSpec(
        key="photo_flooded_field_usda",
        kind="photo",
        filename="flooded_field_usda.jpg",
        title="Flooded farmers field",
        author="U.S. Department of Agriculture",
        page_url="https://commons.wikimedia.org/wiki/File:Flooded_farmers_field_(989).jpg",
        download_url=(
            "https://commons.wikimedia.org/wiki/Special:FilePath/"
            "Flooded_farmers_field_%28989%29.jpg?width=1600"
        ),
        license="CC BY 2.0",
        license_url="https://creativecommons.org/licenses/by/2.0/",
        description="Ground-level flooded agricultural field in North Dakota, USA.",
    ),
    "photo_waterlogged_ground": SampleSpec(
        key="photo_waterlogged_ground",
        kind="photo",
        filename="waterlogged_ground.jpg",
        title="Waterlogged ground",
        author="Philip Halling",
        page_url=(
            "https://commons.wikimedia.org/wiki/File:Waterlogged_ground_-_geograph.org.uk_-_4282102.jpg"
        ),
        download_url=(
            "https://commons.wikimedia.org/wiki/Special:FilePath/"
            "Waterlogged_ground_-_geograph.org.uk_-_4282102.jpg?width=1600"
        ),
        license="CC BY-SA 2.0",
        license_url="https://creativecommons.org/licenses/by-sa/2.0/",
        description="Waterlogged ground near Abergavenny, Wales.",
    ),
}


def _sources_markdown(entries: list[dict[str, Any]]) -> str:
    lines = [
        "# Surse media pentru dezvoltare",
        "",
        "> Fișierele media sunt descărcate în `data/samples/` și nu se comit. Acest fișier este comis.",
        "> Licențele sunt cele indicate pe paginile sursă la data descărcării; "
        "verifică-le înainte de utilizare publică.",
        "",
        "| Fișier | Tip | Titlu | Autor | Sursă | Licență | SHA-256 |",
        "|---|---|---|---|---|---|---|",
    ]
    for entry in entries:
        lines.append(
            "| `{file}` | {kind} | {title} | {author} | [Commons]({page}) | "
            "[{license}]({license_url}) | `{sha}` |".format(
                file=entry["file"],
                kind=entry["kind"],
                title=entry["title"],
                author=entry["author"],
                page=entry["page_url"],
                license=entry["license"],
                license_url=entry["license_url"],
                sha=entry["sha256"],
            )
        )
    lines.extend(
        [
            "",
            "## Note",
            "",
            "- Video-ul este folosit pentru testarea ingestiei media și a HLS (pasul 13).",
            "- Pozele de la sol sunt folosite pentru galerie și ca ground truth vizual fictiv în UI.",
            "- Pentru pozele Commons redimensionate, SHA-256 este al fișierului descărcat, "
            "nu al originalului.",
            "",
        ]
    )
    return "\n".join(lines)


def download_samples(
    out_dir: Path,
    *,
    specs: Iterable[SampleSpec] | None = None,
    force: bool = False,
) -> tuple[Path, Path]:
    """Download curated samples and write SAMPLES.json + SOURCES.md."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    selected = list(specs) if specs is not None else list(SAMPLES.values())
    entries: list[dict[str, Any]] = []
    for spec in selected:
        path = out_dir / spec.filename
        download_file(spec.download_url, path, force=force)
        entries.append(
            {
                "key": spec.key,
                "kind": spec.kind,
                "file": spec.filename,
                "title": spec.title,
                "author": spec.author,
                "page_url": spec.page_url,
                "download_url": spec.download_url,
                "license": spec.license,
                "license_url": spec.license_url,
                "description": spec.description,
                "size": path.stat().st_size,
                "sha256": sha256_file(path),
            }
        )

    retrieved_at = datetime.now(UTC).isoformat(timespec="seconds")
    manifest = {
        "retrieved_at": retrieved_at,
        "samples": entries,
    }
    manifest_path = out_dir / "SAMPLES.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    sources_path = out_dir / "SOURCES.md"
    sources_path.write_text(_sources_markdown(entries), encoding="utf-8")
    return manifest_path, sources_path
