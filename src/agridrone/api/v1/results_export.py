"""Export serializers and minimal PDF reports for H4."""

from __future__ import annotations

import csv
import io
import json
import tempfile
import unicodedata
import zipfile
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from shapely.geometry import Polygon, shape
from shapely.geometry.base import BaseGeometry

from agridrone.core.classes import CLASS_NAMES, ClassCode, get_class_definition

_WGS84_PRJ = (
    'GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563,'
    'AUTHORITY["EPSG","7030"]],AUTHORITY["EPSG","6326"]],PRIMEM["Greenwich",0,'
    'AUTHORITY["EPSG","8901"]],UNIT["degree",0.0174532925199433,'
    'AUTHORITY["EPSG","9122"]],AUTHORITY["EPSG","4326"]]'
)


def _class_name(class_code: Any) -> str:
    try:
        code = ClassCode(int(class_code))
    except (TypeError, ValueError):
        return "unknown"
    return CLASS_NAMES.get(code, "unknown")


def _class_color(class_code: Any) -> str:
    try:
        code = ClassCode(int(class_code))
    except (TypeError, ValueError):
        return ""
    try:
        return get_class_definition(int(code)).color or ""
    except KeyError:
        return ""


def _normalise_features(features: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    normalised: list[dict[str, Any]] = []
    for feature in features:
        geometry = feature.get("geometry")
        properties = feature.get("properties") or {}
        if not geometry:
            continue
        normalised.append(
            {
                "type": "Feature",
                "properties": {
                    "class_code": int(properties.get("class_code", 0)),
                    "area_m2": float(properties.get("area_m2", 0.0)),
                    "confidence": properties.get("confidence"),
                },
                "geometry": geometry,
            }
        )
    return normalised


def export_geojson_bytes(features: Sequence[dict[str, Any]]) -> bytes:
    payload = {"type": "FeatureCollection", "features": _normalise_features(features)}
    return (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def export_csv_bytes(features: Sequence[dict[str, Any]]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(["class_code", "class_name", "area_m2", "confidence", "geometry_wkt"])
    for feature in _normalise_features(features):
        properties = feature["properties"]
        code = properties["class_code"]
        geometry = shape(feature["geometry"])
        writer.writerow(
            [
                code,
                _class_name(code),
                properties["area_m2"],
                "" if properties["confidence"] is None else properties["confidence"],
                geometry.wkt,
            ]
        )
    return buffer.getvalue().encode("utf-8")


def _iter_polygons(geometry: BaseGeometry) -> Iterable[Polygon]:
    if geometry.geom_type == "Polygon":
        yield geometry
    elif geometry.geom_type in {"MultiPolygon", "GeometryCollection"}:
        for part in geometry.geoms:
            yield from _iter_polygons(part)


def _ring_coordinates(ring: Sequence[tuple[float, float]]) -> str:
    return " ".join(f"{lon:.8f},{lat:.8f},0" for lon, lat in ring)


def _kml_polygon(polygon: Polygon) -> str:
    outer = _ring_coordinates(polygon.exterior.coords)
    holes = "".join(
        f"<innerBoundaryIs><LinearRing><coordinates>{_ring_coordinates(interior.coords)}"
        "</coordinates></LinearRing></innerBoundaryIs>"
        for interior in polygon.interiors
    )
    return (
        "<Polygon><outerBoundaryIs><LinearRing><coordinates>"
        f"{outer}</coordinates></LinearRing></outerBoundaryIs>{holes}</Polygon>"
    )


def export_kml_bytes(features: Sequence[dict[str, Any]]) -> bytes:
    placemarks: list[str] = []
    for feature in _normalise_features(features):
        properties = feature["properties"]
        code = properties["class_code"]
        name = escape(_class_name(code))
        description = escape(
            f"class_code={code}; area_m2={properties['area_m2']}; confidence={properties['confidence']}"
        )
        geometry = shape(feature["geometry"])
        for polygon in _iter_polygons(geometry):
            placemarks.append(
                "<Placemark>"
                f"<name>{name}</name>"
                f"<description>{description}</description>"
                f"<styleUrl>#class-{code}</styleUrl>"
                f"{_kml_polygon(polygon)}"
                "</Placemark>"
            )
    body = "".join(placemarks)
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<kml xmlns="http://www.opengis.net/kml/2.2">\n'
        "<Document>\n"
        f"<name>AgriDrone detections</name>\n{body}\n"
        "</Document>\n</kml>\n"
    )
    return document.encode("utf-8")


def export_shapefile_zip_bytes(features: Sequence[dict[str, Any]]) -> bytes:
    import shapefile  # pyshp is part of the geo dependency group

    normalised = _normalise_features(features)
    with tempfile.TemporaryDirectory(prefix="agridrone-shp-") as directory:
        base = Path(directory) / "detections"
        writer = shapefile.Writer(str(base), shapeType=shapefile.POLYGON, encoding="utf-8")
        writer.field("class_code", "N", 10, 0)
        writer.field("class_name", "C", 30)
        writer.field("area_m2", "N", 14, 2)
        writer.field("confidence", "N", 8, 4)

        for feature in normalised:
            properties = feature["properties"]
            code = properties["class_code"]
            geometry = shape(feature["geometry"])
            parts: list[list[tuple[float, float]]] = []
            for polygon in _iter_polygons(geometry):
                parts.append([(float(x), float(y)) for x, y in polygon.exterior.coords])
                for interior in polygon.interiors:
                    parts.append([(float(x), float(y)) for x, y in interior.coords])
            if not parts:
                continue
            writer.poly(parts)
            confidence = properties["confidence"]
            writer.record(
                code,
                _class_name(code),
                properties["area_m2"],
                -1.0 if confidence is None else float(confidence),
            )
        writer.close()

        base.with_suffix(".prj").write_text(_WGS84_PRJ, encoding="utf-8")
        base.with_suffix(".cpg").write_text("UTF-8", encoding="utf-8")

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for suffix in (".shp", ".shx", ".dbf", ".prj", ".cpg"):
                path = base.with_suffix(suffix)
                archive.write(path, arcname=f"detections{suffix}")
        return buffer.getvalue()


def _pdf_safe(text: str) -> str:
    normalised = unicodedata.normalize("NFKD", text).encode("latin-1", "replace").decode("latin-1")
    return normalised.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap_line(line: str, width: int = 95) -> list[str]:
    if len(line) <= width:
        return [line]
    words = line.split()
    if not words:
        return [""]
    wrapped: list[str] = []
    current = words[0]
    for word in words[1:]:
        if len(current) + 1 + len(word) <= width:
            current = f"{current} {word}"
        else:
            wrapped.append(current)
            current = word
    wrapped.append(current)
    return wrapped


def build_report_pdf(lines: Sequence[str]) -> bytes:
    """Build a small, valid single-page PDF with Helvetica text (no dependencies)."""
    text_lines: list[str] = []
    for line in lines:
        text_lines.extend(_wrap_line(line))

    commands = ["BT", "/F1 11 Tf", "50 790 Td", "15 TL"]
    for line in text_lines[:50]:
        commands.append(f"({_pdf_safe(line)}) Tj T*")
    commands.append("ET")
    stream = "\n".join(commands).encode("latin-1")
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>"
        ),
        f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode("ascii"))
        output.extend(body)
        output.extend(b"\nendobj\n")
    xref_offset = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets:
        output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    output.extend(
        (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n").encode(
            "ascii"
        )
    )
    return bytes(output)
