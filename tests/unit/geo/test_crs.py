"""CRS and parcel geometry unit tests."""

from __future__ import annotations

import pytest
from pyproj import Transformer
from shapely.geometry import Polygon, box

from agridrone.core.errors import InvalidInputError
from agridrone.geo.crs import area_ha, inside_romania, to_utm, utm_epsg_for
from agridrone.geo.parcels import normalize_parcel_geometry


def _square_wgs84(width_m: float = 100.0, height_m: float = 100.0) -> dict[str, object]:
    to_utm = Transformer.from_crs(4326, 32635, always_xy=True)
    to_wgs = Transformer.from_crs(32635, 4326, always_xy=True)
    cx, cy = to_utm.transform(27.10, 44.55)
    half_w, half_h = width_m / 2.0, height_m / 2.0
    corners = [
        (cx - half_w, cy - half_h),
        (cx + half_w, cy - half_h),
        (cx + half_w, cy + half_h),
        (cx - half_w, cy + half_h),
        (cx - half_w, cy - half_h),
    ]
    coordinates = [to_wgs.transform(x, y) for x, y in corners]
    return {"type": "Polygon", "coordinates": [coordinates]}


def test_utm_zone_selection() -> None:
    assert utm_epsg_for(box(26.0, 44.0, 27.0, 45.0)) == 32635
    assert utm_epsg_for(box(21.0, 45.0, 22.0, 46.0)) == 32634


def test_area_of_100m_square() -> None:
    assert area_ha(Polygon(_square_wgs84()["coordinates"][0])) == pytest.approx(1.0, abs=0.01)


def test_to_utm_preserves_shape() -> None:
    geometry = Polygon(_square_wgs84(200, 100)["coordinates"][0])
    utm = to_utm(geometry)
    assert utm.is_valid
    assert utm.area == pytest.approx(20_000, rel=0.01)


def test_normalize_parcel_geometry() -> None:
    normalized = normalize_parcel_geometry(_square_wgs84())
    assert normalized.area_ha == pytest.approx(1.0, abs=0.01)
    assert normalized.geometry.geom_type == "MultiPolygon"
    assert inside_romania(normalized.geometry)


def test_outside_romania_is_rejected() -> None:
    outside = {"type": "Point", "coordinates": [10.0, 50.0]}
    with pytest.raises(InvalidInputError):
        normalize_parcel_geometry(outside)


def test_too_large_parcel_is_rejected() -> None:
    huge = _square_wgs84(5000, 5000)
    with pytest.raises(InvalidInputError, match="exceeds"):
        normalize_parcel_geometry(huge)


def test_bowtie_is_repaired() -> None:
    bowtie = {
        "type": "Polygon",
        "coordinates": [
            [
                [27.098, 44.549],
                [27.101, 44.551],
                [27.098, 44.551],
                [27.101, 44.549],
                [27.098, 44.549],
            ]
        ],
    }
    normalized = normalize_parcel_geometry(bowtie)
    assert normalized.geometry.is_valid
    assert normalized.area_ha > 0
