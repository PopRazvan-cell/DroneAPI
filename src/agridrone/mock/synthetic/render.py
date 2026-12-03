"""RGB composition for synthetic scenes."""

from __future__ import annotations

import numpy as np
from scipy import ndimage

from agridrone.mock.synthetic.georef import GeoContext
from agridrone.mock.synthetic.noise import fractal_noise, soft_alpha
from agridrone.mock.synthetic.presets import Preset
from agridrone.mock.synthetic.terrain import TerrainResult
from agridrone.mock.synthetic.texture import TextureResult

_LIGHTING_GAINS: dict[str, tuple[float, float, float]] = {
    "neutral": (1.0, 1.0, 1.0),
    "warm": (1.06, 1.0, 0.90),
    "cool": (0.92, 0.98, 1.07),
}


def render_scene(
    preset: Preset,
    geo: GeoContext,
    terrain: TerrainResult,
    texture: TextureResult,
    rng: np.random.Generator,
    lighting: str = "neutral",
) -> np.ndarray:
    """Compose the RGB orthophoto from soil, water, vegetation and shadows."""
    height, width = geo.height_px, geo.width_px
    rgb = texture.soil_rgb.copy()

    if terrain.wet_soil_mask.any():
        rgb[terrain.wet_soil_mask] *= np.array([0.78, 0.76, 0.72], dtype=np.float32)
    if texture.gap_mask.any():
        rgb[texture.gap_mask] *= 0.94

    if texture.vegetation_mask.any():
        variation = fractal_noise((height, width), rng, base=(16, 16), octaves=4)
        vegetation_color = (
            np.array([58.0, 116.0, 48.0], dtype=np.float32) + (variation[..., None] - 0.5) * 26.0
        )
        vegetation_color[..., 1] += 8.0
        vegetation_color += rng.normal(0.0, 5.0, (height, width, 1)).astype(np.float32)
        rgb[texture.vegetation_mask] = vegetation_color[texture.vegetation_mask]

    if texture.weed_mask.any():
        weed_variation = fractal_noise((height, width), rng, base=(20, 20), octaves=3)
        weed_color = (
            np.array([150.0, 155.0, 55.0], dtype=np.float32) + (weed_variation[..., None] - 0.5) * 24.0
        )
        rgb[texture.weed_mask] = weed_color[texture.weed_mask]

    if terrain.water_mask.any():
        water_noise = fractal_noise((height, width), rng, base=(8, 8), octaves=4)
        water_color = np.array([55.0, 80.0, 92.0], dtype=np.float32) + (water_noise[..., None] - 0.5) * 24.0
        reflection = np.linspace(7.0, 0.0, height, dtype=np.float32)[:, None, None]
        water_color += reflection
        alpha = np.clip(soft_alpha(terrain.water_mask, max(1.0, 0.22 / geo.gsd_m)), 0.0, 1.0)
        rgb = rgb * (1.0 - alpha[..., None]) + water_color * alpha[..., None]

    if texture.shadow_mask.any():
        shadow = ndimage.gaussian_filter(
            texture.shadow_mask.astype(np.float32), sigma=max(1.0, 0.35 / geo.gsd_m)
        )
        shadow = np.clip(shadow * 1.8, 0.0, 0.40)
        rgb *= 1.0 - shadow[..., None]

    gain = np.array(_LIGHTING_GAINS.get(lighting, _LIGHTING_GAINS["neutral"]), dtype=np.float32)
    brightness = rng.uniform(0.94, 1.06)
    rgb = np.clip(rgb * gain * brightness, 0.0, 255.0)
    return rgb.astype(np.uint8)
