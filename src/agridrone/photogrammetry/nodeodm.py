"""NodeODM-backed photogrammetry engine."""

from __future__ import annotations

import contextlib
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import UUID

from pyodm import Node
from pyodm.exceptions import OdmError

from agridrone.geo.cog import to_cog
from agridrone.photogrammetry.metadata import read_raster_metadata
from agridrone.photogrammetry.types import OdmOptions, PhotogrammetryError, PhotogrammetryResult

ProgressCallback = Callable[[dict[str, Any]], None]


class NodeOdmEngine:
    """Run OpenDroneMap through a NodeODM server and download its assets."""

    def __init__(
        self,
        node_url: str,
        *,
        progress_callback: ProgressCallback | None = None,
    ) -> None:
        self.node_url = node_url
        self.progress_callback = progress_callback

    def _notify(self, event: dict[str, Any]) -> None:
        if self.progress_callback is not None:
            self.progress_callback(event)

    def process(
        self,
        flight_id: UUID,
        image_paths: list[Path],
        gcp_file: Path | None,
        options: OdmOptions,
        out_dir: Path,
    ) -> PhotogrammetryResult:
        if len(image_paths) < 3:
            raise PhotogrammetryError(f"NodeODM needs at least 3 overlapping photos; got {len(image_paths)}")
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        files = [str(path) for path in image_paths]
        if gcp_file is not None:
            gcp_copy = out_dir / "gcp_list.txt"
            shutil.copyfile(gcp_file, gcp_copy)
            files.append(str(gcp_copy))

        started = time.monotonic()
        task: Any = None
        try:
            node = Node.from_url(self.node_url, timeout=30)
            self._notify({"stage": "creating", "progress": 0, "flight_id": str(flight_id)})
            task = node.create_task(
                files,
                options.to_nodeodm(),
                name=f"agridrone-flight-{flight_id}",
                progress_callback=lambda progress: self._notify(
                    {"stage": "uploading", "progress": round(float(progress), 2)}
                ),
            )
            task_uuid = getattr(task, "uuid", "")

            def on_status(info: Any) -> None:
                if time.monotonic() - started > options.timeout_s:
                    raise PhotogrammetryError(f"NodeODM task exceeded {options.timeout_s}s timeout")
                self._notify(
                    {
                        "stage": "processing",
                        "task_uuid": task_uuid,
                        "status": str(info.status),
                        "progress": round(float(getattr(info, "progress", 0.0)), 2),
                    }
                )

            task.wait_for_completion(status_callback=on_status, interval=2)
            task.download_assets(str(out_dir))
            info = task.info()
        except OdmError as exc:
            message = str(exc)
            if task is not None:
                with contextlib.suppress(Exception):
                    message = task.info().last_error or message
            elapsed = round(time.monotonic() - started, 2)
            self._notify({"stage": "failed", "error": message, "elapsed_s": elapsed})
            raise PhotogrammetryError(f"NodeODM processing failed: {message}") from exc
        except Exception as exc:
            elapsed = round(time.monotonic() - started, 2)
            self._notify({"stage": "failed", "error": str(exc), "elapsed_s": elapsed})
            raise PhotogrammetryError(f"NodeODM processing failed: {exc}") from exc

        ortho_source = self._find_asset(out_dir, "odm_orthophoto.tif", "orthophoto.tif")
        if ortho_source is None:
            raise PhotogrammetryError("NodeODM did not produce an orthophoto")
        dsm_source = self._find_asset(out_dir, "dsm.tif", "odm_dsm.tif")
        dtm_source = self._find_asset(out_dir, "dtm.tif", "odm_dtm.tif") if options.dtm else None

        ortho_path = out_dir / "orthophoto.cog.tif"
        to_cog(ortho_source, ortho_path, kind="rgb")
        dsm_path = None
        if dsm_source is not None:
            dsm_path = out_dir / "dsm.cog.tif"
            to_cog(dsm_source, dsm_path, kind="dem")
        dtm_path = None
        if dtm_source is not None:
            dtm_path = out_dir / "dtm.cog.tif"
            to_cog(dtm_source, dtm_path, kind="dem")

        metadata = read_raster_metadata(ortho_path)
        report: dict[str, Any] = {
            "engine": "nodeodm",
            "node_url": self.node_url,
            "task_uuid": task_uuid,
            "photos_used": getattr(info, "images_count", len(image_paths)),
            "processing_seconds": round(time.monotonic() - started, 2),
            "node_processing_ms": getattr(info, "processing_time", None),
            "options": options.to_nodeodm(),
            "last_error": getattr(info, "last_error", ""),
        }
        self._notify({"stage": "completed", "task_uuid": task_uuid, "progress": 100})
        return PhotogrammetryResult(
            ortho_path=ortho_path,
            dsm_path=dsm_path,
            dtm_path=dtm_path,
            gsd_cm=metadata.gsd_cm,
            crs=metadata.crs,
            footprint=metadata.footprint,
            report=report,
        )

    @staticmethod
    def _find_asset(root: Path, *names: str) -> Path | None:
        for name in names:
            match = next(root.rglob(name), None)
            if match is not None and match.is_file():
                return match
        return None
