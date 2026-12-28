"""Textures, crop rows, gaps and weeds for synthetic scenes."""

from __future__ import annotations

from dataclasses import dataclass
from math import hypot, pi

import numpy as np
from PIL import Image, ImageDraw
from shapely.geometry import Polygon

from agridrone.mock.synthetic.georef import GeoContext, sample_point_inside, utm_to_pixel
from agridrone.mock.synthetic.noise import fractal_noise
from agridrone.mock.synthetic.presets import Preset
from agridrone.mock.synthetic.terrain import TerrainResult


@dataclass
class TextureResult:
    soil_rgb: np.ndarray
    vegetation_mask: np.ndarray
    weed_mask: np.ndarray
    gap_mask: np.ndarray
    shadow_mask: np.ndarray
    plant_count: int
    row_angle_deg: float | None


def _mask_image(width: int, height: int) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("L", (width, height), 0)
    return image, ImageDraw.Draw(image)


def _as_mask(image: Image.Image) -> np.ndarray:
    return np.asarray(image, dtype=np.uint8) > 0


def _soil_texture(preset: Preset, geo: GeoContext, rng: np.random.Generator) -> np.ndarray:
    height, width = geo.height_px, geo.width_px
    low = fractal_noise((height, width), rng, base=(12, 12), octaves=4)
    grain = rng.normal(0.0, 3.5, (height, width)).astype(np.float32)
    shade = (low - 0.5) * 34.0 + grain
    base = np.array([123.0, 88.0, 60.0], dtype=np.float32)
    soil = base[None, None, :] + shade[..., None]
    soil[..., 1] += (low - 0.5) * 10.0

    angle = rng.uniform(0.0, pi)
    spacing = rng.uniform(0.7, 1.2)
    xx = np.arange(width, dtype=np.float32)[None, :] * geo.gsd_m
    yy = np.arange(height, dtype=np.float32)[:, None] * geo.gsd_m
    phase = (xx * np.cos(angle) + yy * np.sin(angle)) / spacing
    furrows = np.sin(2.0 * np.pi * phase).astype(np.float32)
    soil += furrows[..., None] * np.array([7.0, 5.0, 3.0], dtype=np.float32)
    return np.clip(soil, 0.0, 255.0)


def _draw_weeds(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    geo: GeoContext,
    parcel_polygon: Polygon,
    rng: np.random.Generator,
    count: int,
) -> None:
    for _ in range(count):
        center = sample_point_inside(parcel_polygon, rng)
        radius = rng.uniform(0.08, 0.28)
        px, py = utm_to_pixel(geo, center.x, center.y)
        r = max(1, round(radius / geo.gsd_m))
        draw.ellipse((px - r, py - r, px + r, py + r), fill=255)


def _draw_shadow(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    geo: GeoContext,
    parcel_polygon: Polygon,
    rng: np.random.Generator,
    width_m: float,
    height_m: float,
) -> None:
    center = sample_point_inside(parcel_polygon, rng)
    px, py = utm_to_pixel(geo, center.x, center.y)
    rx = max(2, round(width_m / 2.0 / geo.gsd_m))
    ry = max(2, round(height_m / 2.0 / geo.gsd_m))
    draw.ellipse((px - rx, py - ry, px + rx, py + ry), fill=255)


def _draw_rows(
    preset: Preset,
    geo: GeoContext,
    parcel_polygon: Polygon,
    parcel_mask: np.ndarray,
    rng: np.random.Generator,
    vegetation: Image.Image,
    vegetation_draw: ImageDraw.ImageDraw,
    gaps: Image.Image,
    gaps_draw: ImageDraw.ImageDraw,
    weeds: Image.Image,
    weeds_draw: ImageDraw.ImageDraw,
) -> tuple[int, float]:
    assert preset.row_spacing_m is not None
    assert preset.plant_spacing_m is not None
    height, width = geo.height_px, geo.width_px
    angle_deg = float(rng.uniform(-12.0, 12.0))
    angle = np.deg2rad(angle_deg)
    direction = np.array([np.cos(angle), np.sin(angle)], dtype=np.float32)
    normal = np.array([-np.sin(angle), np.cos(angle)], dtype=np.float32)
    diagonal = hypot(geo.width_m, geo.height_m)
    n_rows = max(1, int(np.floor(geo.height_m / preset.row_spacing_m)))

    gap_specs: list[tuple[int, float, float, float]] = []
    for _ in range(int(rng.integers(5, 16))):
        row_index = int(rng.integers(0, n_rows))
        gap_specs.append(
            (
                row_index,
                float(rng.uniform(-diagonal * 0.3, diagonal * 0.3)),
                float(rng.uniform(1.5, 6.0)),
                max(0.30, preset.row_spacing_m * 0.50),
            )
        )

    plants = 0
    for row_index in range(n_rows):
        v = (row_index - (n_rows - 1) / 2.0) * preset.row_spacing_m
        v += float(rng.uniform(-0.02, 0.02))
        u_values = np.arange(-diagonal / 2.0, diagonal / 2.0, preset.plant_spacing_m)
        for raw_u in u_values:
            u = float(raw_u + rng.uniform(-0.035, 0.035))
            if any(
                spec_row == row_index and abs(u - spec_u) <= spec_length / 2.0
                for spec_row, spec_u, spec_length, _ in gap_specs
            ):
                continue
            x = geo.center_x + u * float(direction[0]) + v * float(normal[0])
            y = geo.center_y + u * float(direction[1]) + v * float(normal[1])
            px, py = utm_to_pixel(geo, x, y)
            col = round(px)
            row = round(py)
            if col < 0 or col >= width or row < 0 or row >= height or not parcel_mask[row, col]:
                continue
            radius = max(1, round(rng.uniform(0.05, 0.085) / geo.gsd_m))
            vegetation_draw.ellipse((px - radius, py - radius, px + radius, py + radius), fill=255)
            plants += 1

    for row_index, u_center, length, half_width in gap_specs:
        v = (row_index - (n_rows - 1) / 2.0) * preset.row_spacing_m
        corners = []
        # Walk the four corners in perimeter order (not a self-intersecting
        # bow-tie: lower-left, lower-right, upper-right, upper-left).
        for u, offset in (
            (u_center - length / 2.0, -half_width),
            (u_center + length / 2.0, -half_width),
            (u_center + length / 2.0, half_width),
            (u_center - length / 2.0, half_width),
        ):
            x = geo.center_x + u * float(direction[0]) + (v + offset) * float(normal[0])
            y = geo.center_y + u * float(direction[1]) + (v + offset) * float(normal[1])
            corners.append(utm_to_pixel(geo, x, y))
        gaps_draw.polygon(corners, fill=255)

    large_polygon = parcel_polygon.buffer(-4.0) if parcel_polygon.area > 80 else parcel_polygon
    large_center = sample_point_inside(large_polygon, rng)
    px, py = utm_to_pixel(geo, large_center.x, large_center.y)
    rx = max(2, round(rng.uniform(3.5, 7.0) / geo.gsd_m))
    ry = max(2, round(rng.uniform(2.5, 4.5) / geo.gsd_m))
    gaps_draw.ellipse((px - rx, py - ry, px + rx, py + ry), fill=255)

    _draw_weeds(weeds, weeds_draw, geo, parcel_polygon, rng, count=int(rng.integers(25, 55)))
    return plants, angle_deg


def _dense_vegetation(
    geo: GeoContext,
    parcel_polygon: Polygon,
    parcel_mask: np.ndarray,
    rng: np.random.Generator,
    gaps: Image.Image,
    gaps_draw: ImageDraw.ImageDraw,
    weeds: Image.Image,
    weeds_draw: ImageDraw.ImageDraw,
) -> tuple[np.ndarray, float | None]:
    height, width = geo.height_px, geo.width_px
    density = fractal_noise((height, width), rng, base=(16, 16), octaves=5)
    # Dense crop: almost continuous cover with a few gaps/rare patches.  The
    # threshold is deliberately low; explicit gaps are drawn below.
    threshold = float(rng.uniform(0.05, 0.12))
    vegetation = parcel_mask & (density > threshold)
    for _ in range(int(rng.integers(5, 11))):
        center = sample_point_inside(parcel_polygon, rng)
        px, py = utm_to_pixel(geo, center.x, center.y)
        rx = max(2, round(rng.uniform(1.5, 6.0) / geo.gsd_m))
        ry = max(2, round(rng.uniform(1.0, 4.0) / geo.gsd_m))
        gaps_draw.ellipse((px - rx, py - ry, px + rx, py + ry), fill=255)
    _draw_weeds(weeds, weeds_draw, geo, parcel_polygon, rng, count=int(rng.integers(20, 45)))
    return vegetation, None


def make_texture(
    preset: Preset,
    geo: GeoContext,
    parcel_polygon: Polygon,
    parcel_mask: np.ndarray,
    terrain: TerrainResult,
    rng: np.random.Generator,
) -> TextureResult:
    """Build soil RGB, vegetation/gap/weed masks and optional shadows."""
    height, width = geo.height_px, geo.width_px
    soil_rgb = _soil_texture(preset, geo, rng)

    vegetation_img, vegetation_draw = _mask_image(width, height)
    gap_img, gap_draw = _mask_image(width, height)
    weed_img, weed_draw = _mask_image(width, height)
    shadow_img, shadow_draw = _mask_image(width, height)

    plant_count = 0
    row_angle_deg: float | None = None

    if preset.kind in {"gaps_rows", "mixed"}:
        plant_count, row_angle_deg = _draw_rows(
            preset,
            geo,
            parcel_polygon,
            parcel_mask,
            rng,
            vegetation_img,
            vegetation_draw,
            gap_img,
            gap_draw,
            weed_img,
            weed_draw,
        )
        vegetation_mask = _as_mask(vegetation_img)
    elif preset.kind == "gaps_dense":
        vegetation_mask, row_angle_deg = _dense_vegetation(
            geo,
            parcel_polygon,
            parcel_mask,
            rng,
            gap_img,
            gap_draw,
            weed_img,
            weed_draw,
        )
    else:
        vegetation_mask = np.zeros((height, width), dtype=bool)
        _draw_weeds(weed_img, weed_draw, geo, parcel_polygon, rng, count=int(rng.integers(8, 20)))

    gap_mask = _as_mask(gap_img)
    weed_mask = _as_mask(weed_img)

    if preset.kind in {"water", "mixed"}:
        _draw_shadow(
            shadow_img,
            shadow_draw,
            geo,
            parcel_polygon,
            rng,
            width_m=float(rng.uniform(10.0, 16.0)),
            height_m=float(rng.uniform(6.0, 10.0)),
        )
    elif preset.kind == "gaps_dense":
        _draw_shadow(
            shadow_img,
            shadow_draw,
            geo,
            parcel_polygon,
            rng,
            width_m=float(rng.uniform(4.0, 7.0)),
            height_m=float(rng.uniform(2.5, 4.5)),
        )

    gap_mask &= parcel_mask & ~terrain.water_mask & ~terrain.wet_soil_mask
    vegetation_mask &= parcel_mask & ~terrain.water_mask & ~terrain.wet_soil_mask & ~gap_mask
    weed_mask &= parcel_mask & ~terrain.water_mask & ~terrain.wet_soil_mask & ~gap_mask
    weed_mask &= ~vegetation_mask
    shadow_mask = _as_mask(shadow_img) & parcel_mask

    return TextureResult(
        soil_rgb=soil_rgb,
        vegetation_mask=vegetation_mask,
        weed_mask=weed_mask,
        gap_mask=gap_mask,
        shadow_mask=shadow_mask,
        plant_count=plant_count,
        row_angle_deg=row_angle_deg,
    )
