"""Fast synthetic photogrammetry engine (default in development)."""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import asdict
from pathlib import Path
from uuid import UUID

from agridrone.photogrammetry.metadata import read_raster_metadata
from agridrone.photogrammetry.types import OdmOptions, PhotogrammetryError, PhotogrammetryResult


class MockEngine:
    """Copy the pre-generated COGs for a synthetic scene instead of running ODM."""

    def __init__(self, scene_dir: Path) -> None:
        self.scene_dir = Path(scene_dir)

    def process(
        self,
        flight_id: UUID,
        image_paths: list[Path],
        gcp_file: Path | None,
        options: OdmOptions,
        out_dir: Path,
    ) -> PhotogrammetryResult:
        started = time.perf_counter()
        source_ortho = self.scene_dir / "orthophoto.cog.tif"
        source_dsm = self.scene_dir / "dsm.cog.tif"
        if not source_ortho.is_file() or not source_dsm.is_file():
            raise PhotogrammetryError(f"Synthetic scene is incomplete: {self.scene_dir}")

        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        ortho_path = out_dir / "orthophoto.cog.tif"
        dsm_path = out_dir / "dsm.cog.tif"
        shutil.copyfile(source_ortho, ortho_path)
        shutil.copyfile(source_dsm, dsm_path)

        dtm_path: Path | None = None
        source_dtm = self.scene_dir / "dtm.cog.tif"
        if source_dtm.is_file():
            dtm_path = out_dir / "dtm.cog.tif"
            shutil.copyfile(source_dtm, dtm_path)

        scene: dict[str, object] = {}
        scene_path = self.scene_dir / "scene.json"
        if scene_path.is_file():
            try:
                scene = json.loads(scene_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                scene = {}

        footprint: dict[str, object] | None = None
        parcel_path = self.scene_dir / "parcel.geojson"
        if parcel_path.is_file():
            try:
                parcel = json.loads(parcel_path.read_text(encoding="utf-8"))
                footprint = parcel["features"][0]["geometry"]
            except (OSError, KeyError, IndexError, json.JSONDecodeError):
                footprint = None

        metadata = read_raster_metadata(ortho_path)
        scene_gsd = scene.get("gsd_m")
        gsd_cm = float(str(scene_gsd)) * 100.0 if scene_gsd is not None else metadata.gsd_cm
        crs = str(scene["crs"]) if "crs" in scene else metadata.crs
        report: dict[str, object] = {
            "engine": "mock",
            "photos_provided": len(image_paths),
            "gcp_used": gcp_file is not None,
            "options": asdict(options),
            "processing_seconds": round(time.perf_counter() - started, 3),
        }
        if scene:
            report["scene_preset"] = scene.get("preset")
            report["scene_seed"] = scene.get("seed")
        return PhotogrammetryResult(
            ortho_path=ortho_path,
            dsm_path=dsm_path,
            dtm_path=dtm_path,
            gsd_cm=gsd_cm,
            crs=crs,
            footprint=footprint or metadata.footprint,
            report=report,
        )
