"""Grid tests (square cells cut by the parcel)."""

from __future__ import annotations

import pytest
from shapely.geometry import Point, box

from agridrone.geo.grid import make_grid


def test_make_grid_rectangular_parcel() -> None:
    parcel = box(0.0, 0.0, 10.0, 6.0)
    grid = make_grid(parcel, 2.0, crs="EPSG:32635")
    assert len(grid) == 15
    assert grid["area_m2"].sum() == 60.0
    assert grid.geometry.iloc[0].bounds == (0.0, 0.0, 2.0, 2.0)
    assert grid.crs is not None and grid.crs.to_epsg() == 32635


def test_make_grid_irregular_parcel_area_is_conserved() -> None:
    parcel = Point(2.0, 2.0).buffer(3.0)
    grid = make_grid(parcel, 1.5)
    assert len(grid) > 0
    assert grid["area_m2"].sum() == pytest.approx(parcel.area)
    assert (grid["area_m2"] <= 1.5 * 1.5 + 1e-9).all()
    assert all(area > 0 for area in grid["area_m2"])
