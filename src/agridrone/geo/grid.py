"""Create a square grid clipped to a parcel."""

from __future__ import annotations

import geopandas as gpd
import shapely
from shapely.geometry import box
from shapely.geometry.base import BaseGeometry


def make_grid(
    parcel_utm: BaseGeometry,
    cell_m: float,
    *,
    crs: str | None = None,
) -> gpd.GeoDataFrame:
    """Return square grid cells (clipped to the parcel) in a UTM CRS.

    The grid is anchored at the parcel's minimum X/Y bounds. Each returned
    polygon is the intersection of one square cell with the parcel.
    """
    if cell_m <= 0:
        raise ValueError("cell_m must be positive")
    if parcel_utm.is_empty:
        raise ValueError("parcel geometry is empty")
    if not parcel_utm.is_valid:
        parcel_utm = shapely.make_valid(parcel_utm)
    min_x, min_y, max_x, max_y = parcel_utm.bounds
    rows = int((max_y - min_y + cell_m - 1e-9) // cell_m)
    cols = int((max_x - min_x + cell_m - 1e-9) // cell_m)
    records: list[dict[str, object]] = []
    for row in range(rows):
        y0 = min_y + row * cell_m
        for col in range(cols):
            x0 = min_x + col * cell_m
            cell = box(x0, y0, x0 + cell_m, y0 + cell_m)
            piece = cell.intersection(parcel_utm)
            if piece.is_empty or piece.area <= 0:
                continue
            records.append(
                {
                    "row": row,
                    "col": col,
                    "area_m2": float(piece.area),
                    "geometry": piece,
                }
            )
    return gpd.GeoDataFrame(
        records,
        columns=["row", "col", "area_m2", "geometry"],
        geometry="geometry",
        crs=crs,
    )
