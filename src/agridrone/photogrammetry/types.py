"""Shared types for photogrammetry engines (step 05)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID


class PhotogrammetryError(RuntimeError):
    """A predictable photogrammetry failure with a user-facing message."""


@dataclass(frozen=True, slots=True)
class OdmOptions:
    """Options passed to OpenDroneMap / NodeODM."""

    orthophoto_resolution_cm: float = 2.0
    feature_quality: str = "high"
    pc_quality: str = "medium"
    rolling_shutter: bool = False
    fast_orthophoto: bool = False
    dsm: bool = True
    dtm: bool = True
    timeout_s: int = 86_400
    extra: dict[str, Any] = field(default_factory=dict)

    def to_nodeodm(self) -> dict[str, Any]:
        options: dict[str, Any] = {
            "orthophoto-resolution": self.orthophoto_resolution_cm,
            "feature-quality": self.feature_quality,
            "pc-quality": self.pc_quality,
            "dsm": self.dsm,
            "dtm": self.dtm,
        }
        if self.rolling_shutter:
            options["rolling-shutter"] = True
        if self.fast_orthophoto:
            options["fast-orthophoto"] = True
        options.update(self.extra)
        return options


@dataclass(frozen=True, slots=True)
class PhotogrammetryResult:
    """Files and quality metadata produced by an engine."""

    ortho_path: Path
    dsm_path: Path | None = None
    dtm_path: Path | None = None
    gsd_cm: float | None = None
    crs: str | None = None
    footprint: dict[str, Any] | None = None
    report: dict[str, Any] = field(default_factory=dict)


class PhotogrammetryEngine(Protocol):
    def process(
        self,
        flight_id: UUID,
        image_paths: list[Path],
        gcp_file: Path | None,
        options: OdmOptions,
        out_dir: Path,
    ) -> PhotogrammetryResult: ...
