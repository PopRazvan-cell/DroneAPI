"""Classical water baseline analyzer (step 07).

Pipeline:
1. clip the orthophoto to the parcel with the geodesic window transform;
2. use illumination-invariant chromaticity plus HSV/Lab-like luminance features;
3. spectral candidates: blue-green dominance, positive green excess, low texture;
4. reject connected candidates that do not touch a DSM/TWI depression prior;
5. classify adjacent textured dark soil as wet soil, post-process and vectorize.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import numpy as np
import rasterio
from PIL import Image
from rasterio.enums import Resampling
from rasterio.warp import reproject
from skimage.filters import gaussian, threshold_otsu
from skimage.measure import label

from agridrone.core.classes import ClassCode
from agridrone.cv.common.base import AnalysisInput, AnalysisResult, AnalysisType
from agridrone.geo.clip import ClippedRaster, clip_to_parcel
from agridrone.geo.cog import to_cog
from agridrone.geo.terrain import depth_in_sink
from agridrone.geo.vectorize import mask_to_polygons

DEFAULT_WATER_PARAMS: dict[str, Any] = {
    # Clip / coverage
    "inner_buffer_m": 0.0,
    # Chromatic spectral decisions (all thresholds are documented in README).
    "illumination": "chromaticity",
    "adaptive_blue_threshold": True,
    "min_blue_dominance": 0.07,
    "max_blue_dominance": 0.18,
    "min_green_excess": 0.015,
    "min_blue_fraction": 0.34,
    "max_saturation": 0.65,
    "min_value": 0.04,
    "max_value": 0.80,
    "max_local_std": 0.010,
    "strong_blue_dominance": 0.10,
    "strong_green_excess": 0.030,
    "local_std_sigma": 2.0,
    # Terrain prior
    "dsm_depth_min_m": 0.005,
    "prior_dilate_m": 1.0,
    # Morphology / areas
    "open_radius_m": 0.05,
    "close_radius_m": 0.10,
    "min_area_m2": 0.5,
    "fill_hole_area_m2": 1.0,
    # Wet soil adjoining water
    "wet_max_value": 0.52,
    "wet_max_saturation": 0.65,
    "wet_min_local_std": 0.005,
    "wet_dilate_m": 1.0,
    "wet_min_area_m2": 0.25,
    # Output
    "write_debug": True,
}


@dataclass(frozen=True, slots=True)
class WaterDetection:
    """Intermediate and final masks from the water detector."""

    classes: np.ndarray
    water: np.ndarray
    wet_soil: np.ndarray
    spectral: np.ndarray
    prior: np.ndarray | None


def _merge_params(params: Mapping[str, Any] | None) -> dict[str, Any]:
    merged = dict(DEFAULT_WATER_PARAMS)
    if params:
        merged.update(params)
    return merged


def _to_rgb_hwc(rgb: np.ndarray) -> np.ndarray:
    array = np.asarray(rgb, dtype=np.float32)
    if array.ndim == 3 and array.shape[0] in (3, 4) and array.shape[2] not in (3, 4):
        array = np.transpose(array, (1, 2, 0))
    if array.ndim != 3 or array.shape[2] < 3:
        raise ValueError("Expected an RGB raster with at least 3 channels")
    array = array[..., :3]
    return np.clip(array / 255.0 if array.max() > 1.0 else array, 0.0, 1.0).astype(np.float32)


def _box_dilate(mask: np.ndarray, radius: int, *, pad_value: int = 0) -> np.ndarray:
    if radius <= 0:
        return mask
    height, width = mask.shape
    if radius <= 2:
        padded = np.pad(mask, radius, mode="constant", constant_values=bool(pad_value))
        result = np.zeros((height, width), dtype=bool)
        for dy in range(2 * radius + 1):
            for dx in range(2 * radius + 1):
                result |= padded[dy : dy + height, dx : dx + width]
        return result
    padded = np.pad(mask.astype(np.int32), radius, mode="constant", constant_values=pad_value)
    integral = np.zeros((padded.shape[0] + 1, padded.shape[1] + 1), dtype=np.int32)
    integral[1:, 1:] = np.cumsum(np.cumsum(padded, axis=0, dtype=np.int32), axis=1, dtype=np.int32)
    k = 2 * radius + 1
    total = integral[k:, k:] - integral[:-k, k:] - integral[k:, :-k] + integral[:-k, :-k]
    return total > 0


def _box_erode(mask: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return mask
    return ~_box_dilate(~mask, radius, pad_value=1)


def _open_close(mask: np.ndarray, open_radius: int, close_radius: int) -> np.ndarray:
    result = mask
    if open_radius > 0:
        result = _box_dilate(_box_erode(result, open_radius), open_radius)
    if close_radius > 0:
        result = _box_erode(_box_dilate(result, close_radius), close_radius)
    return result


def _remove_small_components(mask: np.ndarray, min_pixels: int) -> np.ndarray:
    if min_pixels <= 1 or not mask.any():
        return mask
    labels, count = label(mask, connectivity=2, return_num=True)  # type: ignore[no-untyped-call]
    if count == 0:
        return mask
    sizes = np.bincount(labels.ravel(), minlength=count + 1)
    keep = sizes >= min_pixels
    keep[0] = False
    return cast(np.ndarray, keep[labels])


def _fill_small_holes(mask: np.ndarray, max_pixels: int) -> np.ndarray:
    if max_pixels <= 0 or mask.all():
        return mask
    inverse = ~mask
    labels, count = label(inverse, connectivity=2, return_num=True)  # type: ignore[no-untyped-call]
    if count == 0:
        return mask
    sizes = np.bincount(labels.ravel(), minlength=count + 1)
    border = np.unique(np.concatenate([labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1]]))
    fill = (sizes <= max_pixels) & (np.arange(count + 1) > 0)
    fill[border] = False
    return cast(np.ndarray, mask | fill[labels])


def _keep_components_touching(mask: np.ndarray, prior: np.ndarray) -> np.ndarray:
    if not prior.any():
        return mask
    labels, count = label(mask, connectivity=2, return_num=True)  # type: ignore[no-untyped-call]
    if count == 0:
        return mask
    overlap = np.bincount(labels[prior], minlength=count + 1)
    keep = overlap > 0
    keep[0] = False
    return cast(np.ndarray, keep[labels])


def _local_std(gray: np.ndarray, sigma: float) -> np.ndarray:
    mean = gaussian(gray, sigma=sigma, preserve_range=True, mode="nearest")  # type: ignore[no-untyped-call]
    mean2 = gaussian(gray * gray, sigma=sigma, preserve_range=True, mode="nearest")  # type: ignore[no-untyped-call]
    return cast(np.ndarray, np.sqrt(np.maximum(mean2 - mean * mean, 0.0)).astype(np.float32))


def _features(rgb: np.ndarray, params: Mapping[str, Any]) -> dict[str, np.ndarray]:
    image = _to_rgb_hwc(rgb)
    if params.get("illumination", "chromaticity") == "gray_world":
        means = image.reshape(-1, 3).mean(axis=0)
        target = float(means.mean())
        image = np.clip(image * (target / np.maximum(means, 1e-6))[None, None, :], 0, 1)
    total = np.maximum(image.sum(axis=2), 1e-6)
    r_c = image[..., 0] / total
    g_c = image[..., 1] / total
    b_c = image[..., 2] / total
    gray = image.mean(axis=2)
    max_channel = image.max(axis=2)
    min_channel = image.min(axis=2)
    saturation = (max_channel - min_channel) / np.maximum(max_channel, 1e-6)
    return {
        "rgb": image,
        "r": image[..., 0],
        "g": image[..., 1],
        "b": image[..., 2],
        "r_chroma": r_c,
        "g_chroma": g_c,
        "b_chroma": b_c,
        "blue_dominance": b_c - r_c,
        "exg": 2.0 * g_c - r_c - b_c,
        "value": max_channel,
        "saturation": saturation,
        "gray": gray,
        "local_std": _local_std(gray, float(params["local_std_sigma"])),
    }


def discover_water(
    rgb: np.ndarray,
    valid_mask: np.ndarray,
    *,
    pixel_size_m: float = 0.05,
    dsm_depth: np.ndarray | None = None,
    params: Mapping[str, Any] | None = None,
) -> WaterDetection:
    """Detect water and wet soil from RGB, optional DSM sink depth and parcel mask."""
    if pixel_size_m <= 0:
        raise ValueError("pixel_size_m must be positive")
    cfg = _merge_params(params)
    features = _features(rgb, cfg)
    valid = np.asarray(valid_mask, dtype=bool)
    if valid.shape != features["gray"].shape:
        raise ValueError("valid_mask shape does not match RGB")
    if dsm_depth is not None and dsm_depth.shape != valid.shape:
        raise ValueError("dsm_depth shape does not match RGB")

    blue = features["blue_dominance"]
    blue_threshold = float(cfg["min_blue_dominance"])
    if cfg["adaptive_blue_threshold"]:
        sample = blue[::4, ::4]
        if sample.size and float(sample.max()) > float(sample.min()):
            otsu = float(threshold_otsu(sample))  # type: ignore[no-untyped-call]
            blue_threshold = max(
                float(cfg["min_blue_dominance"]),
                min(float(cfg["max_blue_dominance"]), otsu),
            )
    spectral = (
        valid
        & (blue >= blue_threshold)
        & (features["exg"] >= float(cfg["min_green_excess"]))
        & (features["b_chroma"] >= float(cfg["min_blue_fraction"]))
        & (features["saturation"] <= float(cfg["max_saturation"]))
        & (features["value"] >= float(cfg["min_value"]))
        & (features["value"] <= float(cfg["max_value"]))
        & (features["local_std"] <= float(cfg["max_local_std"]))
    )

    prior: np.ndarray | None = None
    water = spectral
    if dsm_depth is not None:
        prior = valid & np.isfinite(dsm_depth) & (dsm_depth >= float(cfg["dsm_depth_min_m"]))
        if prior.any():
            radius = max(0, round(float(cfg["prior_dilate_m"]) / pixel_size_m))
            prior_dilated = _box_dilate(prior, radius)
            prior = prior_dilated
            # Strong blue-water pixels stand on their own; the terrain prior
            # admits lower-confidence spectral candidates in/around sinks.
            strong = (
                spectral
                & (blue >= float(cfg["strong_blue_dominance"]))
                & (features["exg"] >= float(cfg["strong_green_excess"]))
            )
            water = strong | _keep_components_touching(spectral, prior_dilated)

    open_radius = max(0, round(float(cfg["open_radius_m"]) / pixel_size_m))
    close_radius = max(0, round(float(cfg["close_radius_m"]) / pixel_size_m))
    water = _open_close(water, open_radius, close_radius)
    min_pixels = max(1, round(float(cfg["min_area_m2"]) / (pixel_size_m * pixel_size_m)))
    water = _remove_small_components(water & valid, min_pixels)
    max_hole = max(0, round(float(cfg["fill_hole_area_m2"]) / (pixel_size_m * pixel_size_m)))
    water = _fill_small_holes(water, max_hole) & valid

    wet_radius = max(0, round(float(cfg["wet_dilate_m"]) / pixel_size_m))
    near_water = _box_dilate(water, wet_radius)
    wet_soil = (
        valid
        & ~water
        & near_water
        & (features["value"] <= float(cfg["wet_max_value"]))
        & (features["saturation"] <= float(cfg["wet_max_saturation"]))
        & (features["local_std"] >= float(cfg["wet_min_local_std"]))
    )
    wet_min_pixels = max(1, round(float(cfg["wet_min_area_m2"]) / (pixel_size_m * pixel_size_m)))
    wet_soil = _remove_small_components(wet_soil, wet_min_pixels)

    classes = np.zeros(valid.shape, dtype=np.uint8)
    classes[valid] = int(ClassCode.SOIL)
    classes[wet_soil] = int(ClassCode.WET_SOIL)
    classes[water] = int(ClassCode.WATER)
    return WaterDetection(
        classes=classes,
        water=water,
        wet_soil=wet_soil,
        spectral=spectral,
        prior=prior,
    )


def _dsm_depth_on_clip(
    dsm_path: Path,
    clipped: ClippedRaster,
    ortho_path: Path,
) -> tuple[np.ndarray, float]:
    with rasterio.open(ortho_path) as ortho_ds, rasterio.open(dsm_path) as dsm_ds:
        same_grid = (
            ortho_ds.crs == dsm_ds.crs
            and ortho_ds.transform == dsm_ds.transform
            and ortho_ds.height == dsm_ds.height
            and ortho_ds.width == dsm_ds.width
        )
    depth_full = depth_in_sink(dsm_path, use_whitebox=True)
    if same_grid:
        row = int(clipped.window.row_off)
        col = int(clipped.window.col_off)
        depth = depth_full[row : row + clipped.data.shape[1], col : col + clipped.data.shape[2]]
        if depth.shape == clipped.data.shape[1:]:
            return depth, float(abs(clipped.transform.a))

    destination = np.zeros(clipped.data.shape[1:], dtype=np.float32)
    with rasterio.open(dsm_path) as dsm_ds:
        reproject(
            source=depth_full,
            destination=destination,
            src_transform=dsm_ds.transform,
            src_crs=dsm_ds.crs,
            src_nodata=-9999.0,
            dst_transform=clipped.transform,
            dst_crs=clipped.crs,
            dst_nodata=0.0,
            resampling=Resampling.bilinear,
        )
    return destination, float(abs(clipped.transform.a))


def _write_mask_cog(path: Path, mask: np.ndarray, clipped: ClippedRaster) -> Path:
    temp = path.with_name(f".{path.name}.tmp.tif")
    profile = {
        "driver": "GTiff",
        "height": mask.shape[0],
        "width": mask.shape[1],
        "count": 1,
        "dtype": "uint8",
        "crs": clipped.crs,
        "transform": clipped.transform,
        "nodata": 0,
        "compress": "DEFLATE",
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(temp, "w", **profile) as dataset:
        dataset.write(mask, 1)
    try:
        to_cog(temp, path, kind="mask")
    finally:
        temp.unlink(missing_ok=True)
    return path


def _write_debug(out_dir: Path, detection: WaterDetection) -> dict[str, Path]:
    debug_dir = out_dir / "debug"
    debug_dir.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}
    images = {
        "candidates": detection.spectral,
        "water": detection.water,
        "wet_soil": detection.wet_soil,
    }
    if detection.prior is not None:
        images["prior"] = detection.prior
    for name, mask in images.items():
        destination = debug_dir / f"{name}.png"
        Image.fromarray(mask.astype(np.uint8) * 255).save(destination)
        paths[name] = destination
    return paths


def _zone_stats(water: np.ndarray, pixel_area_m2: float) -> tuple[int, float]:
    labels, count = label(water, connectivity=2, return_num=True)  # type: ignore[no-untyped-call]
    if count == 0:
        return 0, 0.0
    sizes = np.bincount(labels.ravel())[1:]
    return int(count), float(sizes.max() * pixel_area_m2)


class WaterBaselineAnalyzer:
    """Spectral + texture water detector with an optional terrain prior."""

    type = AnalysisType.WATER
    version = "water-baseline-0.1.0"

    def run(self, inp: AnalysisInput, out_dir: Path) -> AnalysisResult:
        cfg = _merge_params(inp.params)
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        clipped = clip_to_parcel(
            inp.ortho_path,
            inp.parcel_geom_utm,
            inner_buffer_m=float(cfg["inner_buffer_m"]),
        )
        pixel_size = float(abs(clipped.transform.a))
        depth: np.ndarray | None = None
        if inp.dsm_path is not None:
            depth, _ = _dsm_depth_on_clip(inp.dsm_path, clipped, inp.ortho_path)
        detection = discover_water(
            clipped.data,
            clipped.valid_mask,
            pixel_size_m=pixel_size,
            dsm_depth=depth,
            params=cfg,
        )

        pixel_area = abs(clipped.transform.a * clipped.transform.e)
        valid_pixels = int(clipped.valid_mask.sum())
        parcel_area_m2 = valid_pixels * pixel_area
        water_area_m2 = float(detection.water.sum()) * pixel_area
        wet_area_m2 = float(detection.wet_soil.sum()) * pixel_area
        zones, max_zone_m2 = _zone_stats(detection.water, pixel_area)
        stats = {
            "parcel_area_m2": float(parcel_area_m2),
            "water_area_m2": float(water_area_m2),
            "water_pct": float(water_area_m2 / parcel_area_m2 * 100.0 if parcel_area_m2 else 0.0),
            "water_zones": float(zones),
            "water_max_zone_m2": float(max_zone_m2),
            "wet_soil_pct": float(wet_area_m2 / parcel_area_m2 * 100.0 if parcel_area_m2 else 0.0),
        }

        mask_path = _write_mask_cog(out_dir / "mask.cog.tif", detection.classes, clipped)
        crs_text = clipped.crs.to_string() if clipped.crs else "EPSG:32635"
        detections = mask_to_polygons(
            detection.classes,
            clipped.transform,
            {int(ClassCode.WATER): "water", int(ClassCode.WET_SOIL): "wet_soil"},
            min_area_m2=float(cfg["min_area_m2"]),
            simplify_m=0.05,
            crs=crs_text,
        )
        if "confidence" not in detections.columns:
            detections["confidence"] = 1.0

        debug_paths: dict[str, Path] = {}
        if cfg["write_debug"]:
            debug_paths = _write_debug(out_dir, detection)
        return AnalysisResult(
            mask_path=mask_path,
            detections=detections,
            stats=stats,
            debug_paths=debug_paths,
        )
