"""Unit tests for the parcel import parsers (no API or database)."""

from __future__ import annotations

import json

import pytest
from shapely.geometry import MultiPolygon, Polygon

from agridrone.core.errors import InvalidInputError
from agridrone.geo.importers import parse_geojson, parse_kml, read_import_file

SQUARE = [[27.098, 44.548], [27.102, 44.548], [27.102, 44.552], [27.098, 44.552], [27.098, 44.548]]


def _geojson(payload: dict[str, object]) -> bytes:
    return json.dumps(payload).encode()


def test_parse_geojson_feature_collection_uses_property_name() -> None:
    content = _geojson(
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"name": "[TEST QA] parcela unu"},
                    "geometry": {"type": "Polygon", "coordinates": [SQUARE]},
                }
            ],
        }
    )

    parcels = parse_geojson(content)

    assert len(parcels) == 1
    assert parcels[0].name == "[TEST QA] parcela unu"
    assert isinstance(parcels[0].geometry, Polygon)


def test_parse_geojson_falls_back_to_indexed_name() -> None:
    content = _geojson({"type": "Polygon", "coordinates": [SQUARE]})

    parcels = parse_geojson(content)

    assert [parcel.name for parcel in parcels] == ["parcel_1"]


def test_parse_geojson_multipolygon() -> None:
    content = _geojson(
        {
            "type": "Feature",
            "properties": {"nume": "[TEST QA] două bucăți"},
            "geometry": {"type": "MultiPolygon", "coordinates": [[SQUARE]]},
        }
    )

    parcels = parse_geojson(content)

    assert len(parcels) == 1
    assert parcels[0].name == "[TEST QA] două bucăți"
    assert isinstance(parcels[0].geometry, MultiPolygon)


def test_parse_geojson_rejects_content_without_polygons() -> None:
    content = _geojson(
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"name": "punct"},
                    "geometry": {"type": "Point", "coordinates": [27.1, 44.55]},
                }
            ],
        }
    )

    with pytest.raises(InvalidInputError, match="No Polygon"):
        parse_geojson(content)


def test_parse_geojson_rejects_invalid_json() -> None:
    with pytest.raises(InvalidInputError, match="Invalid GeoJSON"):
        parse_geojson(b"{not-json")


def test_parse_kml_reads_placemark_name_and_polygon() -> None:
    coordinates = " ".join(f"{lon},{lat},0" for lon, lat in SQUARE)
    content = f"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
  <Document>
    <Placemark>
      <name>[TEST QA] parcela KML</name>
      <Polygon>
        <outerBoundaryIs><LinearRing><coordinates>{coordinates}</coordinates></LinearRing></outerBoundaryIs>
      </Polygon>
    </Placemark>
  </Document>
</kml>
""".encode()

    parcels = parse_kml(content)

    assert len(parcels) == 1
    assert parcels[0].name == "[TEST QA] parcela KML"
    assert isinstance(parcels[0].geometry, Polygon)


def test_read_import_file_dispatches_by_extension() -> None:
    content = _geojson({"type": "Polygon", "coordinates": [SQUARE]})

    assert read_import_file("parcels.geojson", content)[0].name == "parcel_1"
    assert read_import_file("parcels.json", content)[0].name == "parcel_1"


def test_read_import_file_rejects_unknown_format() -> None:
    with pytest.raises(InvalidInputError, match="Unsupported import format"):
        read_import_file("parcels.txt", b"anything")
