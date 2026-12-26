"""Shared analyzer interface and result types (contracts §6)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

import geopandas as gpd
from shapely.geometry.base import BaseGeometry


class AnalysisType(StrEnum):
    WATER = "water"
    GAPS = "gaps"


@dataclass(frozen=True, slots=True)
class AnalysisInput:
    """Everything an analyzer needs to run on one flight orthomosaic."""

    ortho_path: Path
    parcel_geom_utm: BaseGeometry
    dsm_path: Path | None = None
    reference_dsm_path: Path | None = None
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class AnalysisResult:
    """Outputs of one analysis run."""

    mask_path: Path
    detections: gpd.GeoDataFrame
    stats: dict[str, float]
    debug_paths: dict[str, Path] = field(default_factory=dict)


class Analyzer(Protocol):
    type: AnalysisType
    version: str

    def run(self, inp: AnalysisInput, out_dir: Path) -> AnalysisResult: ...
