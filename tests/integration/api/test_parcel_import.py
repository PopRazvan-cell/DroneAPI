"""Parcel import tests for GeoJSON, KML and zipped Stereo70 Shapefile."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from uuid import uuid4

import shapefile
from fastapi.testclient import TestClient
from pyproj import CRS, Transformer


def _square_wgs84() -> list[tuple[float, float]]:
    to_utm = Transformer.from_crs(4326, 32635, always_xy=True)
    to_wgs = Transformer.from_crs(32635, 4326, always_xy=True)
    cx, cy = to_utm.transform(27.10, 44.55)
    half = 50.0
    corners = [
        (cx - half, cy - half),
        (cx + half, cy - half),
        (cx + half, cy + half),
        (cx - half, cy + half),
        (cx - half, cy - half),
    ]
    return [to_wgs.transform(x, y) for x, y in corners]


def _farm(client: TestClient, headers: dict[str, str]) -> dict[str, object]:
    response = client.post(
        "/api/v1/farms",
        headers=headers,
        json={
            "name": f"Import farm {uuid4().hex[:8]}",
            "location": {"type": "Point", "coordinates": [27.10, 44.55]},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _geojson() -> bytes:
    return json.dumps(
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"name": "Geo parcel"},
                    "geometry": {"type": "Polygon", "coordinates": [_square_wgs84()]},
                }
            ],
        }
    ).encode()


def _kml() -> bytes:
    coordinates = " ".join(f"{lon},{lat},0" for lon, lat in _square_wgs84())
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
  <Document>
    <Placemark>
      <name>KML parcel</name>
      <Polygon>
        <outerBoundaryIs>
          <LinearRing><coordinates>{coordinates}</coordinates></LinearRing>
        </outerBoundaryIs>
      </Polygon>
    </Placemark>
  </Document>
</kml>
""".encode()


def _shapefile_zip(tmp_path: Path) -> bytes:
    to_stereo = Transformer.from_crs(4326, 3844, always_xy=True)
    stereo_points = [to_stereo.transform(lon, lat) for lon, lat in _square_wgs84()]
    base = tmp_path / "stereo"
    writer = shapefile.Writer(str(base), shapeType=shapefile.POLYGON)
    writer.field("name", "C", size=50)
    writer.poly([stereo_points])
    writer.record("Stereo parcel")
    writer.close()
    base.with_suffix(".prj").write_text(CRS.from_epsg(3844).to_wkt(), encoding="utf-8")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for suffix in (".shp", ".shx", ".dbf", ".prj"):
            path = base.with_suffix(suffix)
            archive.write(path, arcname=f"stereo{suffix}")
    return buffer.getvalue()


def test_geojson_preview_and_commit(client: TestClient, auth_headers: dict[str, str]) -> None:
    farm = _farm(client, auth_headers)
    preview = client.post(
        "/api/v1/parcels/import",
        headers=auth_headers,
        data={"farm_id": farm["id"], "commit": "false"},
        files={"file": ("parcels.geojson", _geojson(), "application/geo+json")},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["total"] == 1
    assert preview.json()["committed"] == 0

    committed = client.post(
        "/api/v1/parcels/import",
        headers=auth_headers,
        data={"farm_id": farm["id"], "commit": "true"},
        files={"file": ("parcels.geojson", _geojson(), "application/geo+json")},
    )
    assert committed.status_code == 200, committed.text
    assert committed.json()["committed"] == 1
    assert committed.json()["items"][0]["name"] == "Geo parcel"
    assert abs(committed.json()["items"][0]["area_ha"] - 1.0) < 0.05

    listed = client.get(f"/api/v1/parcels?farm_id={farm['id']}", headers=auth_headers)
    assert listed.json()["total"] == 1


def test_kml_preview(client: TestClient, auth_headers: dict[str, str]) -> None:
    farm = _farm(client, auth_headers)
    response = client.post(
        "/api/v1/parcels/import",
        headers=auth_headers,
        data={"farm_id": farm["id"], "commit": "false"},
        files={"file": ("parcels.kml", _kml(), "application/vnd.google-earth.kml+xml")},
    )
    assert response.status_code == 200, response.text
    assert response.json()["items"][0]["name"] == "KML parcel"


def test_stereo70_shapefile_zip(client: TestClient, auth_headers: dict[str, str], tmp_path: Path) -> None:
    farm = _farm(client, auth_headers)
    response = client.post(
        "/api/v1/parcels/import",
        headers=auth_headers,
        data={"farm_id": farm["id"], "commit": "false"},
        files={"file": ("parcels.zip", _shapefile_zip(tmp_path), "application/zip")},
    )
    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    assert item["name"] == "Stereo parcel"
    assert abs(item["area_ha"] - 1.0) < 0.05
