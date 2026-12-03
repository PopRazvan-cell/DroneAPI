"""Georeferencing helpers for synthetic scenes (EPSG:32635 / EPSG:4326)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import shapely
from affine import Affine
from pyproj import Transformer
from rasterio.features import rasterize
from rasterio.transform import from_origin
from shapely.geometry import Point, Polygon, mapping

from agridrone.mock.synthetic.presets import Preset

WGS84_EPSG = 4326
UTM_EPSG = 32635
CENTER_LON = 27.10
CENTER_LAT = 44.55

_TO_UTM = Transformer.from_crs(WGS84_EPSG, UTM_EPSG, always_xy=True)
_FROM_UTM = Transformer.from_crs(UTM_EPSG, WGS84_EPSG, always_xy=True)


@dataclass(frozen=True, slots=True)
class GeoContext:
    crs: str
    transform: Affine
    bounds: tuple[float, float, float, float]
    width_px: int
    height_px: int
    gsd_m: float
    center_x: float
    center_y: float

    @property
    def width_m(self) -> float:
        return self.width_px * self.gsd_m

    @property
    def height_m(self) -> float:
        return self.height_px * self.gsd_m


def build_geo_context(preset: Preset) -> GeoContext:
    center_x, center_y = _TO_UTM.transform(CENTER_LON, CENTER_LAT)
    width_px = preset.width_px
    height_px = preset.height_px
    left = center_x - width_px * preset.gsd_m / 2.0
    top = center_y + height_px * preset.gsd_m / 2.0
    bottom = top - height_px * preset.gsd_m
    right = left + width_px * preset.gsd_m
    return GeoContext(
        crs=f"EPSG:{UTM_EPSG}",
        transform=from_origin(left, top, preset.gsd_m, preset.gsd_m),
        bounds=(left, bottom, right, top),
        width_px=width_px,
        height_px=height_px,
        gsd_m=preset.gsd_m,
        center_x=center_x,
        center_y=center_y,
    )


def make_parcel_polygon(geo: GeoContext, buffer_m: float, rng: np.random.Generator) -> Polygon:
    """Build a slightly irregular parcel polygon inside the raster extent."""
    left, bottom, right, top = geo.bounds
    x0 = left + buffer_m
    x1 = right - buffer_m
    y0 = bottom + buffer_m
    y1 = top - buffer_m
    if x1 - x0 < 2.0 or y1 - y0 < 2.0:
        raise ValueError("Parcel buffer leaves no room for a parcel polygon")

    jitter = min(1.5, max(0.25, buffer_m * 0.2), (x1 - x0) * 0.02, (y1 - y0) * 0.02)
    n = 6
    points: list[tuple[float, float]] = []

    for x in np.linspace(x0, x1, n):
        points.append((float(x), float(y0 + rng.uniform(-jitter, jitter))))
    for y in np.linspace(y0, y1, n)[1:]:
        points.append((float(x1 + rng.uniform(-jitter, jitter)), float(y)))
    for x in np.linspace(x1, x0, n)[1:]:
        points.append((float(x), float(y1 + rng.uniform(-jitter, jitter))))
    for y in np.linspace(y1, y0, n)[1:-1]:
        points.append((float(x0 + rng.uniform(-jitter, jitter)), float(y)))

    polygon = Polygon(points)
    if not polygon.is_valid:
        polygon = polygon.buffer(0)
    if polygon.is_empty or polygon.area <= 0:
        raise ValueError("Generated parcel polygon is empty")
    return polygon


def rasterize_parcel(polygon: Polygon, geo: GeoContext) -> np.ndarray:
    inside = rasterize(
        [(mapping(polygon), 1)],
        out_shape=(geo.height_px, geo.width_px),
        transform=geo.transform,
        fill=0,
        dtype="uint8",
    )
    return inside.astype(bool)


def _transform_coords(coords: np.ndarray) -> np.ndarray:
    lon, lat = _FROM_UTM.transform(coords[:, 0], coords[:, 1])
    return np.column_stack((lon, lat))


def to_wgs84(polygon: Polygon) -> Polygon:
    return shapely.transform(polygon, _transform_coords)  # type: ignore[return-value]


def to_wgs84_point(x: float, y: float) -> tuple[float, float]:
    lon, lat = _FROM_UTM.transform(x, y)
    return float(lon), float(lat)


def bounds_wgs84(geo: GeoContext) -> tuple[float, float, float, float]:
    left, bottom, right, top = geo.bounds
    corners = [_FROM_UTM.transform(x, y) for x in (left, right) for y in (bottom, top)]
    lons = [c[0] for c in corners]
    lats = [c[1] for c in corners]
    return min(lons), min(lats), max(lons), max(lats)


def utm_to_pixel(geo: GeoContext, x: float, y: float) -> tuple[float, float]:
    return (x - geo.bounds[0]) / geo.gsd_m, (geo.bounds[3] - y) / geo.gsd_m


def pixel_to_utm(geo: GeoContext, col: float, row: float) -> tuple[float, float]:
    return geo.bounds[0] + col * geo.gsd_m, geo.bounds[3] - row * geo.gsd_m


def sample_point_inside(polygon: Polygon, rng: np.random.Generator, attempts: int = 100) -> Point:
    minx, miny, maxx, maxy = polygon.bounds
    for _ in range(attempts):
        candidate = Point(rng.uniform(minx, maxx), rng.uniform(miny, maxy))
        if polygon.contains(candidate):
            return candidate
    return polygon.representative_point()
