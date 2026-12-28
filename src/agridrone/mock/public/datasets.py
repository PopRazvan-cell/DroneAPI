"""Public dataset registry for mock/development data."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

DatasetAccess = Literal["automatic", "manual"]
CommercialUse = Literal["allowed", "not_allowed", "unknown"]
ArchiveType = Literal["zip", "tar.gz"]


@dataclass(frozen=True, slots=True)
class DatasetSpec:
    key: str
    name: str
    category: str
    access: DatasetAccess
    source_url: str
    homepage: str
    license: str
    license_url: str | None
    commercial_use: CommercialUse
    approx_size_mb: float | None
    notes: str
    archive_type: ArchiveType = "zip"


DATASETS: dict[str, DatasetSpec] = {
    "odm_brighton_beach": DatasetSpec(
        key="odm_brighton_beach",
        name="OpenDroneMap Brighton Beach (18 images)",
        category="odm",
        access="automatic",
        source_url=(
            "https://codeload.github.com/pierotofy/drone_dataset_brighton_beach/zip/refs/heads/master"
        ),
        homepage="https://github.com/pierotofy/drone_dataset_brighton_beach",
        license="BSD-2-Clause",
        license_url="https://github.com/pierotofy/drone_dataset_brighton_beach/blob/master/LICENSE",
        commercial_use="allowed",
        approx_size_mb=62.0,
        notes=(
            "18 JPEGs with GPS EXIF, plus DSM and point cloud. Small enough for ingestion "
            "and photogrammetry smoke tests."
        ),
    ),
    "odm_aukerman": DatasetSpec(
        key="odm_aukerman",
        name="OpenDroneMap Aukerman (77 images)",
        category="odm",
        access="automatic",
        source_url=("https://codeload.github.com/OpenDroneMap/odm_data_aukerman/zip/refs/heads/master"),
        homepage="https://github.com/OpenDroneMap/odm_data_aukerman",
        license="CC0-1.0",
        license_url="https://github.com/OpenDroneMap/odm_data_aukerman/blob/master/license.txt",
        commercial_use="allowed",
        approx_size_mb=543.0,
        notes="77 JPEGs with GPS EXIF; larger ODM sample for photogrammetry tests.",
    ),
    "agriculture_vision": DatasetSpec(
        key="agriculture_vision",
        name="Agriculture-Vision CVPR 2020",
        category="agriculture-vision",
        access="manual",
        source_url="https://www.agriculture-vision.com/agriculture-vision-2020/dataset",
        homepage="https://github.com/SHI-Labs/Agriculture-Vision",
        license="Agriculture-Vision Dataset Terms of Use (non-commercial research only)",
        license_url="https://www.agriculture-vision.com/dataset-terms",
        commercial_use="not_allowed",
        approx_size_mb=4400.0,
        notes=(
            "RGB+NIR tiles with water, planter-skip and weed labels. Download requires "
            "accepting the terms; do not redistribute or commit the data."
        ),
    ),
    "dronedeploy_sample": DatasetSpec(
        key="dronedeploy_sample",
        name="DroneDeploy Segmentation Benchmark sample",
        category="segmentation",
        access="manual",
        source_url="https://github.com/dronedeploy/dd-ml-segmentation-benchmark",
        homepage="https://github.com/dronedeploy/dd-ml-segmentation-benchmark",
        license="Unknown/restricted; verify with DroneDeploy before use",
        license_url=None,
        commercial_use="unknown",
        approx_size_mb=None,
        notes=(
            "RGB/elevation/label scenes with water and vegetation classes. Verified 2026-12-28: "
            "repository is archived (2022-11-09), has no LICENSE file, and the README/blog state no "
            "data licence; the Dropbox sample URL returned HTTP 403. Obtain written permission from "
            "DroneDeploy before use/redistribution; keep manual."
        ),
    ),
    "weedmap": DatasetSpec(
        key="weedmap",
        name="WeedMap (ETH ASL)",
        category="weed",
        access="manual",
        source_url="https://projects.asl.ethz.ch/datasets/weedmap-2018",
        homepage="https://projects.asl.ethz.ch/datasets/weedmap-2018",
        license="Not stated on the dataset page; verify with ETH ASL",
        license_url="https://doi.org/10.3929/ethz-c-000788571",
        commercial_use="unknown",
        approx_size_mb=5360.0,
        notes=(
            "Sugar-beet UAV imagery with RGB/CIR/NDVI composites and crop/weed masks. "
            "The page does not state a licence explicitly."
        ),
    ),
    "cropandweed": DatasetSpec(
        key="cropandweed",
        name="CropAndWeed (AIT)",
        category="weed",
        access="manual",
        source_url="https://github.com/cropandweed/cropandweed-dataset",
        homepage="https://github.com/cropandweed/cropandweed-dataset",
        license="AIT CropAndWeed non-commercial research licence",
        license_url="https://github.com/cropandweed/cropandweed-dataset/blob/main/LICENCE",
        commercial_use="not_allowed",
        approx_size_mb=14300.0,
        notes=(
            "8,034 ground-level crop/weed images with boxes and masks. Non-commercial; "
            "redistribution is not permitted."
        ),
    ),
}


def get_dataset(key: str) -> DatasetSpec:
    try:
        return DATASETS[key]
    except KeyError as exc:
        available = ", ".join(sorted(DATASETS))
        raise KeyError(f"Unknown dataset {key!r}; choose one of: {available}") from exc


def list_datasets() -> tuple[DatasetSpec, ...]:
    return tuple(DATASETS[key] for key in sorted(DATASETS))
