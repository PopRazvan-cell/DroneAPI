"""Row-crop gap detector with FFT-based row orientation.

FFT is preferred over a skeleton + Hough transform: crop rows are a quasi-
periodic 2D pattern over a large area, while their binary mask is fragmented
by gaps and sparse plants. A 2D FFT averages all rows at once, directly gives
both the normal direction and the spacing, and only needs a few tiles of
downsampled mask. Hough needs a fragile skeletonization/threshold step and its
peaks are dominated by individual plant blobs.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
from affine import Affine
from rasterio.crs import CRS
from rasterio.features import rasterize
from shapely.geometry import Polygon, mapping
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from agridrone.cv.gaps.common import GapDetection, build_gap_detections, make_class_mask
from agridrone.cv.gaps.vegetation import detect_vegetation

DEFAULT_ROWS_PARAMS: dict[str, Any] = {
    "inner_buffer_m": 0.0,
    "fft_downsample": 4,
    "fft_min_freq_m": 0.4,
    "fft_max_freq_m": 2.5,
    "fft_auto_ratio": 1000.0,
    "min_row_spacing_m": 0.25,
    "max_row_spacing_m": 2.0,
    "row_band_half_width_m": 0.10,
    "min_gap_m": 0.5,
    "gap_width_m": None,
    "min_gap_area_m2": 0.05,
    "min_rows": 3,
    "write_debug": True,
    "vegetation": {},
}


@dataclass(frozen=True, slots=True)
class RowOrientation:
    """Estimated row direction and periodicity from the vegetation FFT."""

    angle_deg: float
    spacing_m: float
    confidence: float
    is_periodic: bool


def _downsample_mask(mask: np.ndarray, factor: int) -> np.ndarray:
    if factor <= 1:
        return mask.astype(np.float32)
    height = mask.shape[0] // factor * factor
    width = mask.shape[1] // factor * factor
    if height < factor * 8 or width < factor * 8:
        return mask.astype(np.float32)
    cropped = mask[:height, :width].astype(np.float32)
    return cropped.reshape(height // factor, factor, width // factor, factor).mean(axis=(1, 3))


def estimate_row_fft(
    vegetation: np.ndarray,
    transform: Affine,
    *,
    pixel_size_m: float | None = None,
    params: Mapping[str, Any] | None = None,
) -> RowOrientation | None:
    """Estimate row angle (world x-axis, degrees), spacing (m) and FFT SNR."""
    cfg = dict(DEFAULT_ROWS_PARAMS)
    if params:
        cfg.update(params)
    if pixel_size_m is None:
        pixel_size_m = float(abs(transform.a))
    factor = max(1, int(cfg["fft_downsample"]))
    down = _downsample_mask(np.asarray(vegetation, dtype=bool), factor)
    if down.shape[0] < 8 or down.shape[1] < 8:
        return None
    down = 1.0 * (down > 0.15)
    down = down - down.mean()
    height, width = down.shape
    window = np.outer(np.hanning(height), np.hanning(width))
    power = np.abs(np.fft.fftshift(np.fft.fft2(down * window))) ** 2
    pixel_step = pixel_size_m * factor
    fy_image = np.fft.fftshift(np.fft.fftfreq(height))[:, None] / pixel_step
    fx_image = np.fft.fftshift(np.fft.fftfreq(width))[None, :] / pixel_step
    frequency = np.hypot(fx_image, fy_image)
    band = (frequency >= float(cfg["fft_min_freq_m"])) & (frequency <= float(cfg["fft_max_freq_m"]))
    if not band.any():
        return None
    band_values = power[band]
    top = float(band_values.max())
    mean_power = float(band_values.mean())
    if top <= 0:
        return None
    confidence = top / max(mean_power, 1e-12)
    flat_index = int(np.argmax(np.where(band, power, -1.0)))
    fy_idx, fx_idx = np.unravel_index(flat_index, power.shape)
    fx = float(fx_image[0, fx_idx])
    fy = float(fy_image[fy_idx, 0])
    magnitude = float(np.hypot(fx, fy))
    spacing = 1.0 / magnitude
    # Image row index points south when transform.e < 0; convert to world y.
    y_sign = -1.0 if transform.e < 0 else 1.0
    normal_x, normal_y = fx, fy * y_sign
    row_x, row_y = normal_y, -normal_x
    angle = float(np.degrees(np.arctan2(row_y, row_x)))
    angle = (angle + 90.0) % 180.0 - 90.0
    is_periodic = confidence >= float(cfg["fft_auto_ratio"]) and float(
        cfg["min_row_spacing_m"]
    ) <= spacing <= float(cfg["max_row_spacing_m"])
    if is_periodic and _config_flag(cfg, "refine_projection", True):
        refined_angle, refined_spacing = _refine_by_projection(
            vegetation,
            transform,
            pixel_size_m,
            angle,
            spacing,
        )
        if refined_angle is not None:
            angle = refined_angle
        if refined_spacing is not None:
            spacing = refined_spacing
    return RowOrientation(
        angle_deg=angle,
        spacing_m=spacing,
        confidence=confidence,
        is_periodic=is_periodic,
    )


def _config_flag(cfg: Mapping[str, Any], key: str, default: bool) -> bool:
    value = cfg.get(key, default)
    return bool(default if value is None else value)


def _refine_by_projection(
    vegetation: np.ndarray,
    transform: Affine,
    pixel_size_m: float,
    angle_deg: float,
    spacing_m: float,
) -> tuple[float | None, float | None]:
    """Refine FFT angle/spacing by maximizing perpendicular projection sharpness."""
    rows, cols = np.nonzero(vegetation)
    if len(rows) < 50:
        return None, None
    stride = max(1, len(rows) // 250_000)
    rows = rows[::stride]
    cols = cols[::stride]
    x = transform.c + (cols + 0.5) * transform.a + (rows + 0.5) * transform.b
    y = transform.f + (cols + 0.5) * transform.d + (rows + 0.5) * transform.e
    corners = _world_corners(transform, vegetation.shape)
    x0 = float(np.mean([p[0] for p in corners]))
    y0 = float(np.mean([p[1] for p in corners]))
    dx = x - x0
    dy = y - y0

    def projection(theta_deg: float) -> np.ndarray:
        theta = np.radians(theta_deg)
        s = -np.sin(theta) * dx + np.cos(theta) * dy
        s_min, s_max = float(s.min()), float(s.max())
        bins = max(8, int(np.ceil((s_max - s_min) / 0.05)) + 1)
        indices = np.clip(((s - s_min) / 0.05).astype(np.int64), 0, bins - 1)
        return np.bincount(indices, minlength=bins).astype(np.float64)

    best_angle = angle_deg
    best_score = -1.0
    for delta in np.linspace(-0.6, 0.6, 25):
        hist = projection(angle_deg + float(delta))
        score = float(np.sum(hist * hist))
        if score > best_score:
            best_score = score
            best_angle = angle_deg + float(delta)
    hist = projection(best_angle)
    smooth = np.convolve(hist, np.array([1, 2, 3, 2, 1], dtype=np.float64), mode="same")
    if smooth.max() <= 0:
        return best_angle, None
    candidates = (
        np.where(
            (smooth[1:-1] >= smooth[:-2])
            & (smooth[1:-1] > smooth[2:])
            & (smooth[1:-1] >= 0.06 * float(smooth.max()))
        )[0]
        + 1
    )
    min_distance = max(1, round(spacing_m * 0.6 / 0.05))
    peaks: list[int] = []
    for index in sorted(candidates, key=lambda i: float(smooth[i]), reverse=True):
        if all(abs(int(index) - other) >= min_distance for other in peaks):
            peaks.append(int(index))
    peaks.sort()
    if len(peaks) < 3:
        return best_angle, None
    diffs = np.diff(np.asarray(peaks, dtype=np.float64)) * 0.05
    plausible = diffs[(diffs >= 0.55 * spacing_m) & (diffs <= 1.45 * spacing_m)]
    if plausible.size == 0:
        return best_angle, None
    return best_angle, float(np.median(plausible))


def _world_corners(transform: Affine, shape: tuple[int, int]) -> list[tuple[float, float]]:
    height, width = shape
    return [
        (transform.c + x * transform.a + y * transform.b, transform.f + x * transform.d + y * transform.e)
        for x, y in ((0, 0), (width, 0), (width, height), (0, height))
    ]


def _row_centers(
    vegetation: np.ndarray,
    transform: Affine,
    angle_deg: float,
    spacing_m: float,
    s_step: float,
    s_bounds: tuple[float, float],
    origin: tuple[float, float],
) -> list[float]:
    rows, cols = np.nonzero(vegetation)
    if len(rows) == 0:
        return []
    theta = np.radians(angle_deg)
    cos_t, sin_t = np.cos(theta), np.sin(theta)
    x = transform.c + (cols + 0.5) * transform.a + (rows + 0.5) * transform.b
    y = transform.f + (cols + 0.5) * transform.d + (rows + 0.5) * transform.e
    s = -sin_t * (x - origin[0]) + cos_t * (y - origin[1])
    s_min, s_max = s_bounds
    n_s = max(1, int(np.ceil((s_max - s_min) / s_step)) + 1)
    s_idx = np.clip(((s - s_min) / s_step).astype(np.int64), 0, n_s - 1)
    histogram = np.bincount(s_idx, minlength=n_s).astype(np.float32)
    smooth = np.convolve(histogram, np.array([1, 2, 3, 2, 1], dtype=np.float32), mode="same")
    maximum = float(smooth.max()) if smooth.size else 0.0
    if maximum <= 0:
        return []
    candidates = (
        np.where(
            (smooth[1:-1] >= smooth[:-2]) & (smooth[1:-1] > smooth[2:]) & (smooth[1:-1] >= 0.06 * maximum)
        )[0]
        + 1
    )
    minimum_distance = max(1, round(spacing_m * 0.6 / s_step))
    selected: list[int] = []
    for index in sorted(candidates, key=lambda i: float(smooth[i]), reverse=True):
        if all(abs(int(index) - other) >= minimum_distance for other in selected):
            selected.append(int(index))
    selected.sort()
    centers = [s_min + (index + 0.5) * s_step for index in selected]
    return centers


def _empty_runs(present: np.ndarray, min_length: int) -> list[tuple[int, int]]:
    if len(present) == 0:
        return []
    padded = np.concatenate(([True], present.astype(bool), [True]))
    changes = np.flatnonzero(padded[1:] != padded[:-1])
    runs: list[tuple[int, int]] = []
    for start, end in zip(changes[0::2], changes[1::2], strict=True):
        if end - start >= min_length:
            runs.append((int(start), int(end)))
    return runs


def _rect_in_world(
    t0: float,
    t1: float,
    s_center: float,
    half_width: float,
    angle_deg: float,
    origin: tuple[float, float],
) -> Polygon:
    theta = np.radians(angle_deg)
    cos_t, sin_t = np.cos(theta), np.sin(theta)
    # u = along row, n = perpendicular (world x/y).
    ux, uy = cos_t, sin_t
    nx, ny = -sin_t, cos_t

    def point(t: float, s: float) -> tuple[float, float]:
        return (origin[0] + t * ux + s * nx, origin[1] + t * uy + s * ny)

    corners = [
        point(t0, s_center - half_width),
        point(t1, s_center - half_width),
        point(t1, s_center + half_width),
        point(t0, s_center + half_width),
    ]
    return Polygon(corners)


def detect_gaps_rows(
    rgb: np.ndarray,
    valid_mask: np.ndarray,
    transform: Affine,
    crs: CRS | None,
    parcel_geom_utm: BaseGeometry,
    *,
    pixel_size_m: float | None = None,
    params: Mapping[str, Any] | None = None,
    orientation: RowOrientation | None = None,
) -> GapDetection:
    """Detect row gaps by FFT orientation and perpendicular row profiles."""
    cfg = dict(DEFAULT_ROWS_PARAMS)
    if params:
        cfg.update(params)
    if pixel_size_m is None:
        pixel_size_m = float(abs(transform.a))
    if orientation is None:
        vegetation_detection = detect_vegetation(rgb, valid_mask, cfg.get("vegetation") or {})
        orientation = estimate_row_fft(
            vegetation_detection.vegetation,
            transform,
            pixel_size_m=pixel_size_m,
            params=cfg,
        )
    else:
        vegetation_detection = detect_vegetation(rgb, valid_mask, cfg.get("vegetation") or {})
    if orientation is None:
        raise ValueError("Could not estimate row orientation from FFT")
    vegetation = vegetation_detection.vegetation
    weed = vegetation_detection.weed
    valid = np.asarray(valid_mask, dtype=bool)
    corners = _world_corners(transform, valid.shape)
    origin = (
        float(np.mean([p[0] for p in corners])),
        float(np.mean([p[1] for p in corners])),
    )
    theta = np.radians(orientation.angle_deg)
    cos_t, sin_t = np.cos(theta), np.sin(theta)
    s_corners = [-sin_t * (x - origin[0]) + cos_t * (y - origin[1]) for x, y in corners]
    t_corners = [cos_t * (x - origin[0]) + sin_t * (y - origin[1]) for x, y in corners]
    s_min, s_max = min(s_corners), max(s_corners)
    t_min, t_max = min(t_corners), max(t_corners)
    s_step = max(pixel_size_m, 0.05)
    t_step = max(pixel_size_m, 0.05)
    centers = _row_centers(
        vegetation,
        transform,
        orientation.angle_deg,
        orientation.spacing_m,
        s_step,
        (s_min, s_max),
        origin,
    )

    rows, cols = np.nonzero(vegetation)
    if len(rows) == 0:
        polygon_list: list[BaseGeometry] = []
    else:
        x = transform.c + (cols + 0.5) * transform.a + (rows + 0.5) * transform.b
        y = transform.f + (cols + 0.5) * transform.d + (rows + 0.5) * transform.e
        t_values = cos_t * (x - origin[0]) + sin_t * (y - origin[1])
        s_values = -sin_t * (x - origin[0]) + cos_t * (y - origin[1])
        n_s = max(1, int(np.ceil((s_max - s_min) / s_step)) + 1)
        n_t = max(1, int(np.ceil((t_max - t_min) / t_step)) + 1)
        si = np.clip(((s_values - s_min) / s_step).astype(np.int64), 0, n_s - 1)
        ti = np.clip(((t_values - t_min) / t_step).astype(np.int64), 0, n_t - 1)
        flat = ti * n_s + si
        occupied = np.bincount(flat, minlength=n_t * n_s).reshape(n_t, n_s) > 0
        band_bins = max(1, int(np.ceil(float(cfg["row_band_half_width_m"]) / s_step)))
        gap_width = (
            float(cfg["gap_width_m"]) if cfg["gap_width_m"] is not None else orientation.spacing_m * 1.02
        )
        min_gap_bins = max(1, int(np.ceil(float(cfg["min_gap_m"]) / t_step)))
        polygon_list = []
        for center in centers:
            center_bin = int(np.clip(round((center - s_min) / s_step), 0, n_s - 1))
            low = max(0, center_bin - band_bins)
            high = min(n_s, center_bin + band_bins + 1)
            present = occupied[:, low:high].any(axis=1)
            if not present.any():
                continue
            for start, end in _empty_runs(present, min_gap_bins):
                # A run touching the start/end of the sampled row is an
                # unplanted parcel edge, not an interior crop gap.
                if start == 0 or end == len(present):
                    continue
                t0 = t_min + start * t_step
                t1 = t_min + end * t_step
                polygon = _rect_in_world(
                    t0,
                    t1,
                    center,
                    gap_width / 2.0,
                    orientation.angle_deg,
                    origin,
                ).intersection(parcel_geom_utm)
                if not polygon.is_empty and float(polygon.area) >= float(cfg["min_gap_area_m2"]):
                    polygon_list.append(polygon)
    if polygon_list:
        merged = unary_union(polygon_list)
        geometries = list(merged.geoms) if hasattr(merged, "geoms") else [merged]
        gap_mask = (
            rasterize(
                [(mapping(polygon), 1) for polygon in geometries],
                out_shape=valid.shape,
                transform=transform,
                fill=0,
                dtype="uint8",
            ).astype(bool)
            & valid
        )
    else:
        gap_mask = np.zeros(valid.shape, dtype=bool)
    classes = make_class_mask(valid, vegetation, weed, gap_mask)
    detections = build_gap_detections(gap_mask, weed, transform, crs)
    extra_stats: dict[str, float] = {
        "rows_detected": float(len(centers)),
        "row_angle_deg": float(orientation.angle_deg),
        "row_spacing_m": float(orientation.spacing_m),
        "row_confidence": float(orientation.confidence),
        "veg_cover_pct": float(vegetation.sum() / max(int(valid.sum()), 1) * 100.0),
    }
    return GapDetection(
        classes=classes,
        vegetation=vegetation,
        weed=weed,
        gap_mask=gap_mask,
        detections=detections,
        debug_masks={"vegetation": vegetation, "gap": gap_mask, "weed": weed},
        extra_stats=extra_stats,
    )
