"""Terrain derivatives with WhiteboxTools and numpy fallbacks for small inputs."""

from __future__ import annotations

import heapq
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import numpy as np
import rasterio
from affine import Affine
from rasterio.crs import CRS
from scipy import ndimage

DEFAULT_NODATA = -9999.0
_WHITEBOX_MIN_CELLS = 256 * 256


@dataclass(frozen=True, slots=True)
class _Dem:
    array: np.ndarray
    valid: np.ndarray
    nodata: float
    transform: Affine | None
    crs: CRS | None
    pixel_x: float
    pixel_y: float


def _read_dem(dsm: Path | np.ndarray, nodata: float) -> _Dem:
    if isinstance(dsm, np.ndarray):
        if dsm.ndim != 2:
            raise ValueError("DSM array must be two-dimensional")
        array = np.asarray(dsm, dtype=np.float32)
        valid = np.isfinite(array) & (array != np.float32(nodata))
        return _Dem(array, valid, nodata, None, None, 1.0, 1.0)
    path = Path(dsm)
    with rasterio.open(path) as dataset:
        array = dataset.read(1).astype(np.float32)
        source_nodata = dataset.nodata if dataset.nodata is not None else nodata
        valid = np.isfinite(array) & (array != np.float32(source_nodata))
        masks = dataset.read_masks(1) > 0
        valid &= masks
        return _Dem(
            array,
            valid,
            float(source_nodata),
            dataset.transform,
            dataset.crs,
            float(abs(dataset.transform.a)),
            float(abs(dataset.transform.e)),
        )


def _fill_missing(array: np.ndarray, valid: np.ndarray) -> np.ndarray:
    if valid.all():
        return array.astype(np.float32, copy=True)
    if not valid.any():
        raise ValueError("DSM contains no valid cells")
    indices = ndimage.distance_transform_edt(~valid, return_distances=False, return_indices=True)
    filled = array[tuple(indices)]
    return cast(np.ndarray, filled.astype(np.float32, copy=False))


def _whitebox_enabled(dsm: Path | np.ndarray, dem: _Dem, use_whitebox: bool | None) -> bool:
    if isinstance(dsm, np.ndarray):
        return False
    if use_whitebox is not None:
        return use_whitebox
    return dem.array.size >= _WHITEBOX_MIN_CELLS


def _run_whitebox(
    tool: str,
    source: Path,
    *,
    nodata: float,
    **kwargs: object,
) -> tuple[np.ndarray, np.ndarray] | None:
    try:
        from whitebox import WhiteboxTools

        wbt = WhiteboxTools()
        wbt.verbose = False
        with tempfile.TemporaryDirectory(prefix="agridrone-wbt-") as temporary:
            # WhiteboxTools cannot read float COGs with predictor=3; copy to a
            # plain temporary GeoTIFF first.
            input_path = Path(temporary) / "input.tif"
            with rasterio.open(source) as dataset:
                profile = dataset.profile.copy()
                profile.update(driver="GTiff", compress="NONE")
                profile.pop("predictor", None)
                profile.pop("blockxsize", None)
                profile.pop("blockysize", None)
                profile.pop("tiled", None)
                profile.pop("overviews", None)
                with rasterio.open(input_path, "w", **profile) as plain:
                    plain.write(dataset.read(1), 1)
            output = Path(temporary) / "output.tif"
            getattr(wbt, tool)(str(input_path), str(output), **kwargs)
            if not output.is_file():
                return None
            with rasterio.open(output) as dataset:
                array = dataset.read(1).astype(np.float32)
                valid = np.ones(array.shape, dtype=bool)
                out_nodata = dataset.nodata if dataset.nodata is not None else nodata
                if out_nodata is not None:
                    valid &= np.isfinite(array) & (array != np.float32(out_nodata))
                return array, valid
    except Exception:
        return None


def _whitebox_result(tool: str, source: Path, nodata: float, **kwargs: object) -> np.ndarray | None:
    result = _run_whitebox(tool, source, nodata=nodata, **kwargs)
    if result is None:
        return None
    array, _ = result
    return array


def _priority_flood(array: np.ndarray, valid: np.ndarray, nodata: float) -> np.ndarray:
    """Priority-flood depression filling on a small numpy grid."""
    height, width = array.shape
    filled = array.astype(np.float32, copy=True)
    closed = np.zeros(array.shape, dtype=bool)
    heap: list[tuple[float, int, int]] = []
    if not valid.any():
        raise ValueError("DSM contains no valid cells")

    def seed(row: int, col: int) -> None:
        if valid[row, col] and not closed[row, col]:
            closed[row, col] = True
            heapq.heappush(heap, (float(filled[row, col]), row, col))

    for row in range(height):
        for col in range(width):
            if row in (0, height - 1) or col in (0, width - 1):
                seed(row, col)
    for row, col in zip(*np.where(~valid), strict=True):
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                nr, nc = int(row) + dr, int(col) + dc
                if 0 <= nr < height and 0 <= nc < width and valid[nr, nc]:
                    seed(nr, nc)

    while heap:
        elevation, row, col = heapq.heappop(heap)
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                if dr == 0 and dc == 0:
                    continue
                nr, nc = row + dr, col + dc
                if not (0 <= nr < height and 0 <= nc < width) or not valid[nr, nc]:
                    continue
                if closed[nr, nc]:
                    continue
                closed[nr, nc] = True
                if filled[nr, nc] < elevation:
                    filled[nr, nc] = elevation
                heapq.heappush(heap, (float(filled[nr, nc]), nr, nc))
    filled[~valid] = np.float32(nodata)
    return filled


def fill_depressions(
    dsm: Path | np.ndarray,
    *,
    nodata: float = DEFAULT_NODATA,
    use_whitebox: bool | None = None,
) -> np.ndarray:
    """Fill closed depressions, returning a float32 raster in the input grid."""
    dem = _read_dem(dsm, nodata)
    if _whitebox_enabled(dsm, dem, use_whitebox) and isinstance(dsm, Path):
        wbt = _whitebox_result("fill_depressions", dsm, dem.nodata, fix_flats=True)
        if wbt is not None and wbt.shape == dem.array.shape:
            result = np.where(dem.valid, wbt, np.float32(dem.nodata)).astype(np.float32)
            return cast(np.ndarray, np.maximum(result, dem.array))
    filled = _priority_flood(dem.array, dem.valid, dem.nodata)
    # Ensure filled is never lower than the original valid surface.
    return np.where(dem.valid, np.maximum(filled, dem.array), np.float32(dem.nodata)).astype(np.float32)


def depth_in_sink(
    dsm: Path | np.ndarray,
    *,
    nodata: float = DEFAULT_NODATA,
    use_whitebox: bool | None = None,
) -> np.ndarray:
    """Return positive water depth in closed sinks (filled minus original)."""
    dem = _read_dem(dsm, nodata)
    filled = fill_depressions(dsm, nodata=nodata, use_whitebox=use_whitebox)
    depth = np.maximum(filled - dem.array, 0.0)
    depth[~dem.valid] = 0.0
    return cast(np.ndarray, depth.astype(np.float32))


def _numpy_slope(dem: _Dem) -> np.ndarray:
    filled = _fill_missing(dem.array, dem.valid)
    dz_dy = np.gradient(filled, dem.pixel_y, axis=0)
    dz_dx = np.gradient(filled, dem.pixel_x, axis=1)
    result = np.degrees(np.arctan(np.hypot(dz_dx, dz_dy))).astype(np.float32)
    result[~dem.valid] = 0.0
    return cast(np.ndarray, result)


def slope(
    dsm: Path | np.ndarray,
    *,
    nodata: float = DEFAULT_NODATA,
    use_whitebox: bool | None = None,
) -> np.ndarray:
    """Return terrain slope in degrees."""
    dem = _read_dem(dsm, nodata)
    if _whitebox_enabled(dsm, dem, use_whitebox) and isinstance(dsm, Path):
        wbt = _whitebox_result("slope", dsm, dem.nodata, units="degrees")
        if wbt is not None and wbt.shape == dem.array.shape:
            result = np.where(dem.valid, wbt, 0.0).astype(np.float32)
            return result
    return _numpy_slope(dem)


def _numpy_flow_accumulation(dem: _Dem) -> np.ndarray:
    filled = _fill_missing(dem.array, dem.valid)
    height, width = filled.shape
    receiver = np.full((height, width, 2), -1, dtype=np.int32)
    offsets = [
        (-1, -1),
        (-1, 0),
        (-1, 1),
        (0, -1),
        (0, 1),
        (1, -1),
        (1, 0),
        (1, 1),
    ]
    for row in range(height):
        for col in range(width):
            if not dem.valid[row, col]:
                continue
            best_drop = 0.0
            best: tuple[int, int] | None = None
            for dr, dc in offsets:
                nr, nc = row + dr, col + dc
                if not (0 <= nr < height and 0 <= nc < width) or not dem.valid[nr, nc]:
                    continue
                drop = float(filled[row, col] - filled[nr, nc])
                if drop > best_drop:
                    best_drop = drop
                    best = (nr, nc)
            if best is not None:
                receiver[row, col] = best
    accumulation = np.where(dem.valid, 1.0, 0.0).astype(np.float64)
    valid_indices = np.argwhere(dem.valid)
    order = np.argsort(filled[dem.valid])[::-1]
    for index in order:
        row, col = valid_indices[index]
        nr, nc = receiver[row, col]
        if nr >= 0:
            accumulation[nr, nc] += accumulation[row, col]
    return accumulation.astype(np.float32)


def flow_accumulation(
    dsm: Path | np.ndarray,
    *,
    nodata: float = DEFAULT_NODATA,
    use_whitebox: bool | None = None,
) -> np.ndarray:
    """Return D8 flow accumulation in cells."""
    dem = _read_dem(dsm, nodata)
    if _whitebox_enabled(dsm, dem, use_whitebox) and isinstance(dsm, Path):
        wbt = _whitebox_result("d8_flow_accumulation", dsm, dem.nodata, out_type="cells", log=False)
        if wbt is not None and wbt.shape == dem.array.shape:
            return np.where(dem.valid, wbt, 0.0).astype(np.float32)
    return _numpy_flow_accumulation(dem)


def twi(
    dsm: Path | np.ndarray,
    *,
    nodata: float = DEFAULT_NODATA,
    use_whitebox: bool | None = None,
) -> np.ndarray:
    """Return Topographic Wetness Index from slope and flow accumulation."""
    dem = _read_dem(dsm, nodata)
    accumulation = flow_accumulation(dsm, nodata=nodata, use_whitebox=use_whitebox)
    slope_deg = slope(dsm, nodata=nodata, use_whitebox=use_whitebox)
    slope_rad = np.radians(np.maximum(slope_deg, 0.05))
    specific_area = np.maximum(accumulation, 1.0) * dem.pixel_x
    result = np.log(specific_area / np.tan(slope_rad)).astype(np.float32)
    result[~dem.valid] = 0.0
    return cast(np.ndarray, result)
