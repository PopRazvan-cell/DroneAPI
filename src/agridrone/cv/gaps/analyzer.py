"""Baseline crop-gap analyzer (step 08)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agridrone.cv.common.base import AnalysisInput, AnalysisResult, AnalysisType
from agridrone.cv.gaps.auto import choose_gap_mode
from agridrone.cv.gaps.common import (
    build_gap_detections,
    write_debug_pngs,
    write_mask_cog,
    zone_stats,
)
from agridrone.cv.gaps.dense import DEFAULT_DENSE_PARAMS, detect_gaps_dense
from agridrone.cv.gaps.rows import DEFAULT_ROWS_PARAMS, detect_gaps_rows
from agridrone.cv.gaps.vegetation import detect_vegetation
from agridrone.geo.clip import clip_to_parcel

DEFAULT_GAPS_PARAMS: dict[str, Any] = {
    "mode": "auto",
    "inner_buffer_m": 0.0,
    "write_debug": True,
    "vegetation": {},
    **{key: value for key, value in DEFAULT_DENSE_PARAMS.items() if key not in {"vegetation"}},
    **{key: value for key, value in DEFAULT_ROWS_PARAMS.items() if key not in {"vegetation"}},
}


class GapsBaselineAnalyzer:
    """Dense-grid or row-profile crop gap detector selected automatically."""

    type = AnalysisType.GAPS
    version = "gaps-baseline-0.1.0"

    def run(self, inp: AnalysisInput, out_dir: Path) -> AnalysisResult:
        cfg = dict(DEFAULT_GAPS_PARAMS)
        cfg.update(inp.params)
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        clipped = clip_to_parcel(
            inp.ortho_path,
            inp.parcel_geom_utm,
            inner_buffer_m=float(cfg["inner_buffer_m"]),
        )
        rgb = clipped.data[:3]
        valid = clipped.valid_mask
        pixel_size = float(abs(clipped.transform.a))
        vegetation_detection = detect_vegetation(rgb, valid, cfg.get("vegetation") or {})
        decision = choose_gap_mode(
            vegetation_detection.vegetation,
            clipped.transform,
            pixel_size_m=pixel_size,
            params=cfg,
        )
        if decision.mode == "rows":
            if decision.orientation is not None:
                # Reuse the already computed FFT orientation.
                params = dict(cfg)
                params["mode"] = "rows"
                detection = detect_gaps_rows(
                    rgb,
                    valid,
                    clipped.transform,
                    clipped.crs,
                    inp.parcel_geom_utm,
                    pixel_size_m=pixel_size,
                    params=params,
                    orientation=decision.orientation,
                )
            else:
                detection = detect_gaps_rows(
                    rgb,
                    valid,
                    clipped.transform,
                    clipped.crs,
                    inp.parcel_geom_utm,
                    pixel_size_m=pixel_size,
                    params=cfg,
                )
        else:
            detection = detect_gaps_dense(
                rgb,
                valid,
                clipped.transform,
                clipped.crs,
                inp.parcel_geom_utm,
                pixel_size_m=pixel_size,
                params=cfg,
            )

        pixel_area = abs(
            clipped.transform.a * clipped.transform.e - clipped.transform.b * clipped.transform.d
        )
        valid_pixels = int(valid.sum())
        parcel_area = float(valid_pixels * pixel_area)
        gap_area = float(detection.gap_mask.sum() * pixel_area)
        weed_area = float(detection.weed.sum() * pixel_area)
        zones, max_zone = zone_stats(detection.gap_mask, pixel_area)
        stats: dict[str, float] = {
            "parcel_area_m2": parcel_area,
            "veg_cover_pct": float(vegetation_detection.vegetation.sum() / max(valid_pixels, 1) * 100.0),
            "gap_area_m2": gap_area,
            "gap_pct": float(gap_area / parcel_area * 100.0 if parcel_area else 0.0),
            "gap_zones": float(zones),
            "gap_max_zone_m2": float(max_zone),
            "weed_pct": float(weed_area / parcel_area * 100.0 if parcel_area else 0.0),
            "selected_rows": 1.0 if decision.mode == "rows" else 0.0,
        }
        stats.update(detection.extra_stats)
        stats["veg_cover_pct"] = float(vegetation_detection.vegetation.sum() / max(valid_pixels, 1) * 100.0)
        if decision.orientation is not None:
            stats.setdefault("row_confidence", float(decision.orientation.confidence))

        mask_path = write_mask_cog(
            out_dir / "mask.cog.tif",
            detection.classes,
            clipped.transform,
            clipped.crs,
        )
        detections = detection.detections
        if len(detections) == 0:
            detections = build_gap_detections(
                detection.gap_mask, detection.weed, clipped.transform, clipped.crs
            )
        debug_paths: dict[str, Path] = {}
        if cfg["write_debug"]:
            debug_paths = write_debug_pngs(out_dir, detection.debug_masks)
        return AnalysisResult(
            mask_path=mask_path,
            detections=detections,
            stats=stats,
            debug_paths=debug_paths,
        )
