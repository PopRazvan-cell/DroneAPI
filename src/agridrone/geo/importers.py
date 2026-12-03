"""Import polygons from GeoJSON, KML and zipped Shapefile."""

from __future__ import annotations

import io
import json
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any
from xml.etree import ElementTree

import shapefile  # type: ignore[import-untyped]
from pyproj import CRS
from shapely.geometry import MultiPolygon, Polygon, shape
from shapely.geometry.base import BaseGeometry

from agridrone.core.errors import InvalidInputError
from agridrone.geo.crs import WGS84, transform_geometry


@dataclass(frozen=True, slots=True)
class ImportedParcel:
    name: str
    geometry: BaseGeometry


def _name_from_properties(properties: dict[str, Any], fallback: str) -> str:
    for key in ("name", "Name", "NAME", "nume", "Nume", "parcel", "PARCEL"):
        value = properties.get(key)
        if value:
            return str(value)
    return fallback


def _polygon_from_geojson(geometry: dict[str, Any], name: str) -> ImportedParcel | None:
    geometry_type = geometry.get("type")
    if geometry_type not in {"Polygon", "MultiPolygon"}:
        return None
    try:
        parsed = shape(geometry)
    except Exception as exc:
        raise InvalidInputError(f"Invalid geometry for {name}: {exc}") from exc
    return ImportedParcel(name=name, geometry=parsed)


def parse_geojson(content: bytes) -> list[ImportedParcel]:
    try:
        payload = json.loads(content.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidInputError(f"Invalid GeoJSON: {exc}") from exc

    results: list[ImportedParcel] = []
    if payload.get("type") == "FeatureCollection":
        for index, feature in enumerate(payload.get("features", []), start=1):
            geometry = feature.get("geometry") or {}
            name = _name_from_properties(feature.get("properties") or {}, f"parcel_{index}")
            parcel = _polygon_from_geojson(geometry, name)
            if parcel:
                results.append(parcel)
    elif payload.get("type") == "Feature":
        geometry = payload.get("geometry") or {}
        name = _name_from_properties(payload.get("properties") or {}, "parcel_1")
        parcel = _polygon_from_geojson(geometry, name)
        if parcel:
            results.append(parcel)
    else:
        parcel = _polygon_from_geojson(payload, "parcel_1")
        if parcel:
            results.append(parcel)
    if not results:
        raise InvalidInputError("No Polygon or MultiPolygon found in GeoJSON")
    return results


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _coordinates(text: str | None) -> list[tuple[float, float]]:
    if not text:
        return []
    points: list[tuple[float, float]] = []
    for token in text.split():
        parts = token.split(",")
        if len(parts) >= 2:
            try:
                points.append((float(parts[0]), float(parts[1])))
            except ValueError as exc:
                raise InvalidInputError(f"Invalid KML coordinate: {token}") from exc
    return points


def _parse_kml_polygon(element: ElementTree.Element) -> Polygon | None:
    outer: list[tuple[float, float]] | None = None
    holes: list[list[tuple[float, float]]] = []
    for boundary in element.iter():
        if _local_name(boundary.tag) not in {"outerBoundaryIs", "innerBoundaryIs"}:
            continue
        ring = next(
            (child for child in boundary.iter() if _local_name(child.tag) == "coordinates"),
            None,
        )
        points = _coordinates(ring.text if ring is not None else None)
        if len(points) < 3:
            continue
        if _local_name(boundary.tag) == "outerBoundaryIs":
            outer = points
        else:
            holes.append(points)
    if outer is None:
        return None
    return Polygon(outer, holes)


def parse_kml(content: bytes) -> list[ImportedParcel]:
    try:
        root = ElementTree.fromstring(content)
    except ElementTree.ParseError as exc:
        raise InvalidInputError(f"Invalid KML: {exc}") from exc

    results: list[ImportedParcel] = []
    for index, placemark in enumerate(
        (element for element in root.iter() if _local_name(element.tag) == "Placemark"),
        start=1,
    ):
        name_element = next((child for child in placemark if _local_name(child.tag) == "name"), None)
        name = (
            name_element.text.strip() if name_element is not None and name_element.text else f"parcel_{index}"
        )
        polygons = [
            polygon
            for polygon in (
                _parse_kml_polygon(element)
                for element in placemark.iter()
                if _local_name(element.tag) == "Polygon"
            )
            if polygon is not None
        ]
        if not polygons:
            continue
        geometry: BaseGeometry = polygons[0] if len(polygons) == 1 else MultiPolygon(polygons)
        results.append(ImportedParcel(name=name, geometry=geometry))
    if not results:
        raise InvalidInputError("No Polygon found in KML")
    return results


def _read_zip_member(archive: zipfile.ZipFile, names: dict[str, str], suffix: str) -> bytes | None:
    name = names.get(suffix)
    return archive.read(name) if name else None


def parse_shapefile_zip(content: bytes) -> list[ImportedParcel]:
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as exc:
        raise InvalidInputError(f"Invalid zip archive: {exc}") from exc

    members = {
        PurePosixPath(info.filename).suffix.lower(): info.filename
        for info in archive.infolist()
        if not info.is_dir()
    }
    if ".shp" not in members:
        raise InvalidInputError("ZIP archive does not contain a .shp file")
    if ".prj" not in members:
        raise InvalidInputError("Shapefile ZIP must include a .prj file")
    shp = _read_zip_member(archive, members, ".shp")
    shx = _read_zip_member(archive, members, ".shx")
    dbf = _read_zip_member(archive, members, ".dbf")
    prj = _read_zip_member(archive, members, ".prj")
    assert shp is not None and prj is not None
    try:
        source_crs = CRS.from_wkt(prj.decode("utf-8-sig", errors="replace"))
    except Exception as exc:
        raise InvalidInputError(f"Invalid .prj: {exc}") from exc

    reader = shapefile.Reader(
        shp=io.BytesIO(shp),
        shx=io.BytesIO(shx) if shx else None,
        dbf=io.BytesIO(dbf) if dbf else None,
    )
    results: list[ImportedParcel] = []
    for index, shape_record in enumerate(reader.iterShapeRecords(), start=1):
        geometry = shape(shape_record.shape.__geo_interface__)
        if not isinstance(geometry, (Polygon, MultiPolygon)):
            continue
        if source_crs != WGS84 and not source_crs.equals(WGS84):
            geometry = transform_geometry(geometry, source_crs, WGS84)
        record = shape_record.record.as_dict()
        name = _name_from_properties(record, f"parcel_{index}")
        results.append(ImportedParcel(name=name, geometry=geometry))
    if not results:
        raise InvalidInputError("No Polygon found in shapefile")
    return results


def read_import_file(filename: str, content: bytes) -> list[ImportedParcel]:
    suffix = PurePosixPath(filename).suffix.lower()
    if suffix in {".geojson", ".json"}:
        return parse_geojson(content)
    if suffix == ".kml":
        return parse_kml(content)
    if suffix == ".zip":
        return parse_shapefile_zip(content)
    raise InvalidInputError("Unsupported import format; use GeoJSON, KML or zipped Shapefile")
