"""Verified dataset licence and access metadata for step 09.

The values below were checked on 2026-12-28 against the official sources.
They are copied into ``manifest.parquet`` and ``sources.json`` so that every
tile is traceable to its dataset terms.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Literal

CommercialUse = Literal["allowed", "not_allowed", "unknown"]
Redistribution = Literal["allowed", "not_allowed", "not_allowed_without_permission", "unknown"]


@dataclass(frozen=True, slots=True)
class SourceLicense:
    key: str
    name: str
    source_url: str
    license: str
    license_url: str | None
    commercial_use: CommercialUse
    redistribution: Redistribution
    access: str
    verified_at: str
    evidence: tuple[str, ...]
    notes: str

    def as_dict(self) -> dict[str, object]:
        payload = asdict(self)
        payload["evidence"] = list(self.evidence)
        return payload


SOURCES: dict[str, SourceLicense] = {
    "synthetic": SourceLicense(
        key="synthetic",
        name="AgriDrone synthetic generator (step 02A)",
        source_url="internal://agridrone/mock/synthetic",
        license="Project-generated synthetic data; no third-party dataset restrictions",
        license_url=None,
        commercial_use="allowed",
        redistribution="allowed",
        access="automatic",
        verified_at="2026-12-28",
        evidence=("Generated deterministically by src/agridrone/mock/synthetic.",),
        notes="Synthetic RGB/DSM/masks generated in this repository for pipeline development.",
    ),
    "dronedeploy": SourceLicense(
        key="dronedeploy",
        name="DroneDeploy Segmentation Benchmark (sample/medium)",
        source_url="https://github.com/dronedeploy/dd-ml-segmentation-benchmark",
        license="No explicit licence found: repository archived, no LICENSE file, dataset terms not stated",
        license_url=None,
        commercial_use="unknown",
        redistribution="not_allowed_without_permission",
        access="manual_restricted",
        verified_at="2026-12-28",
        evidence=(
            "https://github.com/dronedeploy/dd-ml-segmentation-benchmark",
            "https://github.com/dronedeploy/dd-ml-segmentation-benchmark (archived 2022-11-09; no LICENSE; README has no licence section)",
            "https://www.dronedeploy.com/blog/dronedeploy-segmentation-benchmark-challenge",
            "https://community.drivendata.org/t/official-pre-trained-models-external-data-thread/4003 (confirms unknown licence)",
            "Dropbox sample URL in libs/datasets.py returned HTTP 403 on 2026-12-28",
        ),
        notes=(
            "Do not redistribute or commit DroneDeploy data. Obtain written permission from "
            "DroneDeploy before commercial use or redistribution. The original sample link is "
            "currently unreachable (HTTP 403); provide an authorised local copy for Pas 2."
        ),
    ),
    "agriculture_vision": SourceLicense(
        key="agriculture_vision",
        name="Agriculture-Vision (CVPR 2020/2021)",
        source_url="https://www.agriculture-vision.com/agriculture-vision-2021/dataset-2021",
        license=(
            "IntelinAir Agriculture-Vision Dataset Terms of Use: non-commercial academic "
            "research only; no redistribution; official channel only"
        ),
        license_url="https://www.agriculture-vision.com/dataset-terms",
        commercial_use="not_allowed",
        redistribution="not_allowed",
        access="manual_restricted",
        verified_at="2026-12-28",
        evidence=(
            "https://www.agriculture-vision.com/dataset-terms",
            "https://github.com/SHI-Labs/Agriculture-Vision",
            "https://huggingface.co/datasets/shi-labs/Agriculture-Vision (21,033,702,578 bytes; terms still apply)",
        ),
        notes=(
            "Non-commercial academic research only. Do not commit/redistribute tiles. "
            "Only acquire through the official channel and cite the CVPR 2020 paper. "
            "Not downloaded in this workspace."
        ),
    ),
    "odm_brighton_beach": SourceLicense(
        key="odm_brighton_beach",
        name="OpenDroneMap Brighton Beach (18 raw images + DSM)",
        source_url="https://github.com/pierotofy/drone_dataset_brighton_beach",
        license="BSD-2-Clause",
        license_url="https://github.com/pierotofy/drone_dataset_brighton_beach/blob/master/LICENSE",
        commercial_use="allowed",
        redistribution="allowed",
        access="automatic",
        verified_at="2026-12-28",
        evidence=("https://github.com/pierotofy/drone_dataset_brighton_beach/blob/master/LICENSE",),
        notes=(
            "Raw drone photos and DSM only; no pixel-level segmentation labels are distributed, "
            "so it is not converted as supervised ML data."
        ),
    ),
}


def source_license(key: str) -> SourceLicense:
    """Return verified licence metadata for a dataset key."""
    try:
        return SOURCES[key]
    except KeyError as exc:
        available = ", ".join(sorted(SOURCES))
        raise KeyError(f"Unknown source {key!r}; choose one of: {available}") from exc
