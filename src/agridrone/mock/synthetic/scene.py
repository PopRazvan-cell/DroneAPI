"""Synthetic scene orchestration and output writing."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from rasterio import features
from rasterio.enums import Resampling
from scipy import ndimage
from shapely.geometry import Polygon, mapping, shape

from agridrone.mock.synthetic.georef import (
    GeoContext,
    bounds_wgs84,
    build_geo_context,
    make_parcel_polygon,
    rasterize_parcel,
    to_wgs84,
)
from agridrone.mock.synthetic.presets import Preset, get_preset
from agridrone.mock.synthetic.raster import write_cog, write_preview
from agridrone.mock.synthetic.render import render_scene
from agridrone.mock.synthetic.terrain import TerrainResult, make_terrain
from agridrone.mock.synthetic.texture import TextureResult, make_texture

LIGHTING_OPTIONS = ("neutral", "warm", "cool")


@dataclass(frozen=True, slots=True)
class SceneResult:
    preset: Preset
    seed: int
    out_dir: Path
    metrics: dict[str, float]
    files: dict[str, Path]


def _truth_mask(
    parcel_mask: np.ndarray,
    terrain: TerrainResult,
    texture: TextureResult,
) -> np.ndarray:
    truth = np.zeros(parcel_mask.shape, dtype=np.uint8)
    truth[parcel_mask] = 1
    truth[texture.vegetation_mask] = 2
    truth[texture.weed_mask] = 5
    truth[terrain.wet_soil_mask] = 4
    truth[terrain.water_mask] = 3
    truth[~parcel_mask] = 0
    return truth


def _zone_stats(mask: np.ndarray, pixel_area_m2: float) -> tuple[int, float]:
    labels, count = ndimage.label(mask, structure=np.ones((3, 3), dtype=np.uint8))
    if count == 0:
        return 0, 0.0
    sizes = np.bincount(labels.ravel())[1:]
    return int(count), float(sizes.max() * pixel_area_m2)


def _metrics(
    parcel_area_m2: float,
    pixel_area_m2: float,
    terrain: TerrainResult,
    texture: TextureResult,
    gap_mask: np.ndarray,
) -> dict[str, float]:
    def area(mask: np.ndarray) -> float:
        return float(mask.sum() * pixel_area_m2)

    def percent(value_m2: float) -> float:
        return value_m2 / parcel_area_m2 * 100.0 if parcel_area_m2 > 0 else 0.0

    water_area = area(terrain.water_mask)
    wet_area = area(terrain.wet_soil_mask)
    vegetation_area = area(texture.vegetation_mask)
    weed_area = area(texture.weed_mask)
    gap_area = area(gap_mask)
    water_zones, water_max_zone = _zone_stats(terrain.water_mask, pixel_area_m2)
    gap_zones, gap_max_zone = _zone_stats(gap_mask, pixel_area_m2)

    metrics: dict[str, float] = {
        "parcel_area_m2": round(parcel_area_m2, 2),
        "water_area_m2": round(water_area, 2),
        "water_pct": round(percent(water_area), 4),
        "water_zones": float(water_zones),
        "water_max_zone_m2": round(water_max_zone, 2),
        "wet_soil_pct": round(percent(wet_area), 4),
        "veg_cover_pct": round(percent(vegetation_area), 4),
        "gap_area_m2": round(gap_area, 2),
        "gap_pct": round(percent(gap_area), 4),
        "gap_zones": float(gap_zones),
        "gap_max_zone_m2": round(gap_max_zone, 2),
        "weed_pct": round(percent(weed_area), 4),
    }
    if texture.plant_count > 0:
        metrics["plants_per_ha"] = round(texture.plant_count / (parcel_area_m2 / 10_000.0), 1)
    return metrics


def _vectorize_mask(mask: np.ndarray, geo: GeoContext, min_area_m2: float = 0.05) -> list[Polygon]:
    polygons: list[Polygon] = []
    for geometry, value in features.shapes(mask.astype(np.uint8), mask=mask, transform=geo.transform):
        if not value:
            continue
        polygon = shape(geometry)
        if not polygon.is_valid:
            polygon = polygon.buffer(0)
        polygon = polygon.simplify(0.05, preserve_topology=True)
        if polygon.is_empty or polygon.area < min_area_m2:
            continue
        polygons.append(polygon)
    return polygons


def _write_geojson(path: Path, features_payload: list[dict[str, Any]]) -> None:
    payload = {"type": "FeatureCollection", "features": features_payload}
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def generate_scene(
    preset_name: str,
    seed: int,
    out_dir: Path,
    *,
    water_level_delta_m: float = 0.0,
    lighting: str = "neutral",
    overwrite: bool = False,
) -> SceneResult:
    """Generate one deterministic synthetic scene."""
    preset = get_preset(preset_name)
    if lighting not in LIGHTING_OPTIONS:
        raise ValueError(f"Unknown lighting {lighting!r}; choose one of: {', '.join(LIGHTING_OPTIONS)}")
    out_dir = Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()) and not overwrite:
        raise FileExistsError(f"Output directory is not empty: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)

    rng = np.random.default_rng(seed)
    geo = build_geo_context(preset)
    parcel_polygon = make_parcel_polygon(geo, preset.parcel_buffer_m, rng)
    parcel_mask = rasterize_parcel(parcel_polygon, geo)
    terrain = make_terrain(preset, geo, parcel_polygon, parcel_mask, rng, water_level_delta_m)
    texture = make_texture(preset, geo, parcel_polygon, parcel_mask, terrain, rng)
    rgb = render_scene(preset, geo, terrain, texture, rng, lighting)

    gap_mask = texture.gap_mask & parcel_mask & ~terrain.water_mask & ~terrain.wet_soil_mask
    truth_mask = _truth_mask(parcel_mask, terrain, texture)
    truth_mask[gap_mask] = 1

    gap_polygons_utm = _vectorize_mask(gap_mask, geo)
    gap_polygons_wgs84 = [to_wgs84(polygon) for polygon in gap_polygons_utm]
    parcel_wgs84 = to_wgs84(parcel_polygon)
    pixel_area_m2 = geo.gsd_m * geo.gsd_m
    metrics = _metrics(parcel_polygon.area, pixel_area_m2, terrain, texture, gap_mask)

    files: dict[str, Path] = {
        "orthophoto": out_dir / "orthophoto.cog.tif",
        "dsm": out_dir / "dsm.cog.tif",
        "dsm_dry": out_dir / "dsm_dry.cog.tif",
        "truth_mask": out_dir / "truth_mask.cog.tif",
        "parcel": out_dir / "parcel.geojson",
        "preview": out_dir / "preview.jpg",
    }

    write_cog(
        files["orthophoto"],
        np.transpose(rgb, (2, 0, 1)),
        geo.transform,
        geo.crs,
        overview_resampling=Resampling.average,
    )
    write_cog(
        files["dsm"],
        terrain.dsm_wet,
        geo.transform,
        geo.crs,
        nodata=-9999.0,
        overview_resampling=Resampling.average,
    )
    write_cog(
        files["dsm_dry"],
        terrain.dsm_dry,
        geo.transform,
        geo.crs,
        nodata=-9999.0,
        overview_resampling=Resampling.average,
    )
    write_cog(
        files["truth_mask"],
        truth_mask,
        geo.transform,
        geo.crs,
        nodata=0,
        overview_resampling=Resampling.nearest,
    )
    write_preview(rgb, files["preview"])
    if texture.shadow_mask.any():
        files["shadow_mask"] = out_dir / "shadow_mask.cog.tif"
        write_cog(
            files["shadow_mask"],
            texture.shadow_mask.astype(np.uint8),
            geo.transform,
            geo.crs,
            nodata=0,
            overview_resampling=Resampling.nearest,
        )

    parcel_feature = {
        "type": "Feature",
        "properties": {
            "name": f"{preset.name}_{seed}",
            "preset": preset.name,
            "area_m2": round(parcel_polygon.area, 2),
        },
        "geometry": mapping(parcel_wgs84),
    }
    _write_geojson(files["parcel"], [parcel_feature])

    if preset.kind.startswith("gaps") or gap_polygons_wgs84:
        gaps_path = out_dir / "truth_gaps.geojson"
        gap_features = []
        for polygon_utm, polygon in zip(gap_polygons_utm, gap_polygons_wgs84, strict=True):
            gap_features.append(
                {
                    "type": "Feature",
                    "properties": {"area_m2": round(polygon_utm.area, 2)},
                    "geometry": mapping(polygon),
                }
            )
        _write_geojson(gaps_path, gap_features)
        files["truth_gaps"] = gaps_path

    scene_payload: dict[str, Any] = {
        "generator": "agridrone.mock.synthetic",
        "preset": preset.name,
        "seed": seed,
        "gsd_m": preset.gsd_m,
        "crs": geo.crs,
        "width_px": geo.width_px,
        "height_px": geo.height_px,
        "bbox_utm": [round(value, 3) for value in geo.bounds],
        "bbox_wgs84": [round(value, 8) for value in bounds_wgs84(geo)],
        "parcel_area_m2": round(parcel_polygon.area, 2),
        "metrics": metrics,
        "water_level_delta_m": water_level_delta_m,
        "lighting": lighting,
        "row_angle_deg": texture.row_angle_deg,
        "row_spacing_m": preset.row_spacing_m,
        "depression_count": len(terrain.depressions),
        "gap_count": len(gap_polygons_wgs84),
        "files": {key: path.name for key, path in files.items()},
    }
    scene_path = out_dir / "scene.json"
    scene_path.write_text(json.dumps(scene_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    files["scene"] = scene_path

    return SceneResult(
        preset=preset,
        seed=seed,
        out_dir=out_dir,
        metrics=metrics,
        files=files,
    )
