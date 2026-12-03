"""Terrain and water generation for synthetic scenes."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import ndimage
from shapely.geometry import Polygon

from agridrone.mock.synthetic.georef import GeoContext, sample_point_inside
from agridrone.mock.synthetic.noise import fractal_noise
from agridrone.mock.synthetic.presets import Preset


@dataclass(frozen=True, slots=True)
class Depression:
    center_x: float
    center_y: float
    sigma_m: float
    depth_m: float
    water_level_m: float


@dataclass
class TerrainResult:
    dsm_dry: np.ndarray
    dsm_wet: np.ndarray
    water_mask: np.ndarray
    wet_soil_mask: np.ndarray
    depressions: tuple[Depression, ...]


def _coordinate_grid(geo: GeoContext) -> tuple[np.ndarray, np.ndarray]:
    xs = geo.bounds[0] + (np.arange(geo.width_px, dtype=np.float32) + 0.5) * geo.gsd_m
    ys = geo.bounds[3] - (np.arange(geo.height_px, dtype=np.float32) + 0.5) * geo.gsd_m
    return xs[None, :], ys[:, None]


def make_terrain(
    preset: Preset,
    geo: GeoContext,
    parcel_polygon: Polygon,
    parcel_mask: np.ndarray,
    rng: np.random.Generator,
    water_level_delta_m: float = 0.0,
) -> TerrainResult:
    """Generate dry/wet DSM, water mask and wet-soil ring."""
    height, width = parcel_mask.shape
    xs, ys = _coordinate_grid(geo)

    slope_x = rng.uniform(-0.0015, 0.0015)
    slope_y = rng.uniform(-0.0015, 0.0015)
    base = (
        1.0
        + slope_x * (xs - geo.center_x)
        + slope_y * (ys - geo.center_y)
        + (fractal_noise((height, width), rng, base=(8, 8), octaves=6) - 0.5) * 0.08
    ).astype(np.float32)

    dsm_dry = base.copy()
    dsm_wet = dsm_dry.copy()
    water_mask = np.zeros((height, width), dtype=bool)
    wet_soil_mask = np.zeros((height, width), dtype=bool)
    depressions: list[Depression] = []

    has_water = preset.kind in {"water", "mixed"}
    if has_water:
        inset = min(5.0, max(0.5, min(preset.width_m, preset.height_m) * 0.05))
        safe_polygon = parcel_polygon.buffer(-inset)
        if safe_polygon.is_empty:
            safe_polygon = parcel_polygon

        count = 1 if preset.kind == "mixed" else int(rng.integers(4, 8))
        level_map = np.full((height, width), -np.inf, dtype=np.float32)

        for _ in range(count):
            sigma = float(rng.uniform(2.0, 4.0) if preset.kind == "mixed" else rng.uniform(9.0, 24.0))
            depth = float(rng.uniform(0.03, 0.08) if preset.kind == "mixed" else rng.uniform(0.08, 0.24))
            center = sample_point_inside(safe_polygon, rng)
            cx, cy = float(center.x), float(center.y)
            col = int(np.clip((cx - geo.bounds[0]) / geo.gsd_m, 0, width - 1))
            row = int(np.clip((geo.bounds[3] - cy) / geo.gsd_m, 0, height - 1))
            surface_center = float(base[row, col])
            fill_fraction = float(rng.uniform(0.45, 0.82))
            water_level = surface_center - depth * (1.0 - fill_fraction) + water_level_delta_m

            distance2 = (xs - cx) ** 2 + (ys - cy) ** 2
            dsm_dry -= (depth * np.exp(-0.5 * distance2 / (sigma * sigma))).astype(np.float32)
            depressions.append(
                Depression(
                    center_x=cx,
                    center_y=cy,
                    sigma_m=sigma,
                    depth_m=depth,
                    water_level_m=water_level,
                )
            )

        for depression in depressions:
            distance2 = (xs - depression.center_x) ** 2 + (ys - depression.center_y) ** 2
            local = distance2 <= (2.8 * depression.sigma_m) ** 2
            local &= dsm_dry < depression.water_level_m
            local &= parcel_mask
            water_mask |= local
            level_map[local] = np.maximum(level_map[local], np.float32(depression.water_level_m))

        dsm_wet = dsm_dry.copy()
        if water_mask.any():
            dsm_wet[water_mask] = level_map[water_mask]

        ring_px = max(1, round(0.8 / geo.gsd_m))
        dilated = ndimage.binary_dilation(water_mask, iterations=ring_px)
        wet_soil_mask = dilated & ~water_mask & parcel_mask

    return TerrainResult(
        dsm_dry=dsm_dry,
        dsm_wet=dsm_wet,
        water_mask=water_mask,
        wet_soil_mask=wet_soil_mask,
        depressions=tuple(depressions),
    )
