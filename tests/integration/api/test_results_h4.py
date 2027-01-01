"""H4 results API integration tests (synthetic demo data until the pipeline lands)."""

from __future__ import annotations

import asyncio
import csv
import io
import zipfile
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID, uuid4
from xml.etree import ElementTree as ET

import shapefile
from fastapi.testclient import TestClient
from pyproj import Transformer
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from agridrone.api.deps import get_current_user
from agridrone.core.ids import uuid7
from agridrone.db.models import AnalysisRun, Detection, Orthomosaic, WeatherEvent


def _square_geojson(size_m: float = 220.0) -> dict[str, object]:
    to_utm = Transformer.from_crs(4326, 32635, always_xy=True)
    to_wgs = Transformer.from_crs(32635, 4326, always_xy=True)
    cx, cy = to_utm.transform(27.10, 44.55)
    corners = [
        (cx - size_m / 2, cy - size_m / 2),
        (cx + size_m / 2, cy - size_m / 2),
        (cx + size_m / 2, cy + size_m / 2),
        (cx - size_m / 2, cy + size_m / 2),
        (cx - size_m / 2, cy - size_m / 2),
    ]
    return {
        "type": "Polygon",
        "coordinates": [[to_wgs.transform(x, y) for x, y in corners]],
    }


def _create_scene(
    client: TestClient,
    headers: dict[str, str],
    *,
    with_flights: bool = True,
) -> dict[str, str]:
    farm = client.post(
        "/api/v1/farms",
        headers=headers,
        json={
            "name": f"Results farm {uuid4().hex[:8]}",
            "location": {"type": "Point", "coordinates": [27.10, 44.55]},
        },
    )
    assert farm.status_code == 201, farm.text
    farm_id = str(farm.json()["id"])

    parcel = client.post(
        "/api/v1/parcels",
        headers=headers,
        json={"farm_id": farm_id, "name": "Parcela H4", "geom": _square_geojson()},
    )
    assert parcel.status_code == 201, parcel.text
    parcel_id = str(parcel.json()["id"])

    flight_ids: list[str] = []
    if with_flights:
        for flight_type, flown_at in (
            ("reference_dry", "2026-05-10T08:00:00Z"),
            ("post_rain", "2026-05-18T09:00:00Z"),
            ("post_rain", "2026-05-23T09:00:00Z"),
        ):
            flight = client.post(
                "/api/v1/flights",
                headers=headers,
                json={
                    "parcel_id": parcel_id,
                    "flown_at": flown_at,
                    "type": flight_type,
                    "altitude_m": 80,
                    "status": "succeeded",
                },
            )
            assert flight.status_code == 201, flight.text
            flight_ids.append(str(flight.json()["id"]))

    return {"farm_id": farm_id, "parcel_id": parcel_id, "flight_ids": flight_ids}


def _timeline(client: TestClient, headers: dict[str, str], parcel_id: str) -> dict[str, object]:
    response = client.get(f"/api/v1/parcels/{parcel_id}/timeline", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_timeline_stats_summary_weather(client: TestClient, auth_headers: dict[str, str]) -> None:
    scene = _create_scene(client, auth_headers)
    farm_id = scene["farm_id"]
    parcel_id = scene["parcel_id"]

    timeline = _timeline(client, auth_headers, parcel_id)
    assert timeline["parcel_id"] == parcel_id
    items = timeline["items"]
    assert [item["flight"]["type"] for item in items] == ["reference_dry", "post_rain", "post_rain"]
    assert all(item["analysis_status"] == "succeeded" for item in items)
    assert all(item["orthomosaic_id"] for item in items)
    assert all(item["analysis"] and item["analysis"]["status"] == "succeeded" for item in items)
    first_analysis = items[0]["analysis"]
    assert first_analysis["water_pct"] == 4.2
    assert first_analysis["gap_pct"] == 2.6
    assert first_analysis["water_area_m2"] > 0
    analysis_ids = [item["analysis"]["id"] for item in items]
    assert len(set(analysis_ids)) == 3
    # Repeated call is deterministic.
    assert _timeline(client, auth_headers, parcel_id) == timeline

    stats = client.get(f"/api/v1/parcels/{parcel_id}/stats", headers=auth_headers)
    assert stats.status_code == 200, stats.text
    stats_body = stats.json()
    assert len(stats_body["items"]) == 3
    assert [point["water_pct"] for point in stats_body["items"]] == [4.2, 10.5, 8.4]
    assert [point["gap_pct"] for point in stats_body["items"]] == [2.6, 0.8, 1.2]
    assert [point["flight_type"] for point in stats_body["items"]] == [
        "reference_dry",
        "post_rain",
        "post_rain",
    ]
    filtered = client.get(
        f"/api/v1/parcels/{parcel_id}/stats",
        headers=auth_headers,
        params={"from": "2026-05-17T00:00:00Z", "to": "2026-05-20T00:00:00Z", "metric": "water_pct"},
    )
    assert filtered.status_code == 200, filtered.text
    assert len(filtered.json()["items"]) == 1
    assert filtered.json()["items"][0]["water_pct"] == 10.5
    bad_metric = client.get(f"/api/v1/parcels/{parcel_id}/stats?metric=nope", headers=auth_headers)
    assert bad_metric.status_code == 422
    assert bad_metric.headers["content-type"].startswith("application/problem+json")

    summary = client.get(f"/api/v1/farms/{farm_id}/summary", headers=auth_headers)
    assert summary.status_code == 200, summary.text
    summary_items = summary.json()["items"]
    assert len(summary_items) == 1
    assert summary_items[0]["parcel_id"] == parcel_id
    assert summary_items[0]["water_pct"] == 8.4
    assert summary_items[0]["water_trend_pct"] == -2.1
    assert summary_items[0]["gap_pct"] == 1.2
    assert summary_items[0]["gap_trend_pct"] == 0.4

    weather = client.get(f"/api/v1/farms/{farm_id}/weather", headers=auth_headers)
    assert weather.status_code == 200, weather.text
    weather_items = weather.json()["items"]
    assert [item["rainfall_mm"] for item in weather_items] == [3.4, 22.8, 14.6]
    recorded = [datetime.fromisoformat(item["recorded_at"].replace("Z", "+00:00")) for item in weather_items]
    assert recorded == [
        datetime(2026, 5, 12, 9, 0, tzinfo=UTC),
        datetime(2026, 5, 17, 9, 0, tzinfo=UTC),
        datetime(2026, 5, 20, 9, 0, tzinfo=UTC),
    ]
    weather_filtered = client.get(
        f"/api/v1/farms/{farm_id}/weather",
        headers=auth_headers,
        params={"from": "2026-05-15T00:00:00Z", "to": "2026-05-18T00:00:00Z"},
    )
    assert weather_filtered.status_code == 200
    assert [item["rainfall_mm"] for item in weather_filtered.json()["items"]] == [22.8]

    # Other organizations must not see the resources.
    client.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        org_id=uuid4(), email="other@agridrone.local", role="admin"
    )
    try:
        for path in (
            f"/api/v1/farms/{farm_id}/summary",
            f"/api/v1/farms/{farm_id}/weather",
            f"/api/v1/parcels/{parcel_id}/timeline",
            f"/api/v1/parcels/{parcel_id}/stats",
        ):
            hidden = client.get(path, headers=auth_headers)
            assert hidden.status_code == 404, (path, hidden.text)
    finally:
        client.app.dependency_overrides.pop(get_current_user, None)


def test_detections_tilejson_and_tiles(client: TestClient, auth_headers: dict[str, str]) -> None:
    scene = _create_scene(client, auth_headers)
    parcel_id = scene["parcel_id"]
    timeline = _timeline(client, auth_headers, parcel_id)
    first_item = timeline["items"][0]
    analysis_id = first_item["analysis"]["id"]
    ortho_id = first_item["orthomosaic_id"]

    detections = client.get(f"/api/v1/analyses/{analysis_id}/detections.geojson", headers=auth_headers)
    assert detections.status_code == 200, detections.text
    assert detections.headers["content-type"].startswith("application/geo+json")
    collection = detections.json()
    assert collection["type"] == "FeatureCollection"
    class_codes = {feature["properties"]["class_code"] for feature in collection["features"]}
    assert {3, 4, 5, 6} <= class_codes
    for feature in collection["features"]:
        assert feature["properties"]["area_m2"] > 0
        assert feature["properties"]["confidence"] is not None
        assert feature["geometry"]["type"] in {"Polygon", "MultiPolygon"}

    water_only = client.get(
        f"/api/v1/analyses/{analysis_id}/detections.geojson?class=water", headers=auth_headers
    )
    assert water_only.status_code == 200
    water_features = water_only.json()["features"]
    assert water_features
    assert all(feature["properties"]["class_code"] == 3 for feature in water_features)
    numeric_filter = client.get(
        f"/api/v1/analyses/{analysis_id}/detections.geojson?class=3", headers=auth_headers
    )
    assert numeric_filter.json()["features"] == water_features
    bad_filter = client.get(
        f"/api/v1/analyses/{analysis_id}/detections.geojson?class=lava", headers=auth_headers
    )
    assert bad_filter.status_code == 422

    tilejson = client.get(f"/api/v1/orthomosaics/{ortho_id}/tilejson?layer=ortho", headers=auth_headers)
    assert tilejson.status_code == 200, tilejson.text
    payload = tilejson.json()
    assert payload["tilejson"] == "3.0.0"
    assert payload["bounds"][0] < payload["bounds"][2]
    assert payload["center"][0] < 28
    assert payload["tiles"][0].startswith(f"/api/v1/orthomosaics/{ortho_id}/tiles/")
    assert "{z}/{x}/{y}.png" in payload["tiles"][0]
    for layer in ("dsm", "mask", "prob_water"):
        layer_response = client.get(
            f"/api/v1/orthomosaics/{ortho_id}/tilejson", headers=auth_headers, params={"layer": layer}
        )
        assert layer_response.status_code == 200, layer_response.text
        assert f"layer={layer}" in layer_response.json()["tiles"][0]
    invalid_layer = client.get(f"/api/v1/orthomosaics/{ortho_id}/tilejson?layer=nope", headers=auth_headers)
    assert invalid_layer.status_code == 422

    tile_url = payload["tiles"][0].replace("{z}", "15").replace("{x}", "18850").replace("{y}", "11844")
    tile = client.get(tile_url)
    assert tile.status_code == 200, tile.text
    assert tile.headers["content-type"] == "image/png"
    assert tile.content.startswith(b"\x89PNG\r\n\x1a\n")
    unsigned_url = tile_url.split("?")[0] + "?layer=ortho"
    assert client.get(unsigned_url).status_code == 403
    tampered = tile_url[:-2] + ("00" if not tile_url.endswith("00") else "11")
    assert client.get(tampered).status_code == 403
    bearer_tile = client.get(unsigned_url, headers=auth_headers)
    assert bearer_tile.status_code == 200
    bad_coords = client.get(tile_url.replace("/15/18850/11844", "/15/99999/11844"))
    assert bad_coords.status_code == 422
    missing_ortho = client.get(f"/api/v1/orthomosaics/{uuid4()}/tilejson?layer=ortho", headers=auth_headers)
    assert missing_ortho.status_code == 404

    client.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        org_id=uuid4(), email="other@agridrone.local", role="admin"
    )
    try:
        hidden_tilejson = client.get(
            f"/api/v1/orthomosaics/{ortho_id}/tilejson?layer=ortho", headers=auth_headers
        )
        assert hidden_tilejson.status_code == 404
        hidden_detections = client.get(
            f"/api/v1/analyses/{analysis_id}/detections.geojson", headers=auth_headers
        )
        assert hidden_detections.status_code == 404
    finally:
        client.app.dependency_overrides.pop(get_current_user, None)


def test_compare_risk_map_exports_and_report(client: TestClient, auth_headers: dict[str, str]) -> None:
    scene = _create_scene(client, auth_headers)
    parcel_id = scene["parcel_id"]
    timeline = _timeline(client, auth_headers, parcel_id)
    analysis_a = timeline["items"][1]["analysis"]["id"]
    analysis_b = timeline["items"][2]["analysis"]["id"]

    compare = client.get(
        f"/api/v1/parcels/{parcel_id}/compare",
        headers=auth_headers,
        params={"a": analysis_a, "b": analysis_b},
    )
    assert compare.status_code == 200, compare.text
    compare_body = compare.json()
    assert compare_body["parcel_id"] == parcel_id
    assert compare_body["a"]["analysis_id"] == analysis_a
    assert compare_body["b"]["analysis_id"] == analysis_b
    assert compare_body["delta"]["water_pct"] == -2.1
    assert compare_body["appeared"]["area_m2"] > 0
    assert compare_body["disappeared"]["area_m2"] > 0
    assert compare_body["persistent"]["area_m2"] > 0
    assert compare_body["appeared"]["geojson"]["type"] == "FeatureCollection"
    same = client.get(
        f"/api/v1/parcels/{parcel_id}/compare",
        headers=auth_headers,
        params={"a": analysis_a, "b": analysis_a},
    )
    assert same.status_code == 422

    risk = client.post(f"/api/v1/parcels/{parcel_id}/risk-map", headers=auth_headers)
    assert risk.status_code == 200, risk.text
    risk_body = risk.json()
    assert risk_body["status"] == "succeeded"
    assert risk_body["analyses_count"] == 3
    assert risk_body["max_frequency"] == 3
    risk_tilejson = client.get(risk_body["tilejson_url"], headers=auth_headers)
    assert risk_tilejson.status_code == 200, risk_tilejson.text
    risk_payload = risk_tilejson.json()
    assert risk_payload["tiles"][0].startswith(f"/api/v1/risk-maps/{risk_body['id']}/tiles/")
    risk_tile_url = (
        risk_payload["tiles"][0].replace("{z}", "15").replace("{x}", "18850").replace("{y}", "11844")
    )
    risk_tile = client.get(risk_tile_url)
    assert risk_tile.status_code == 200
    assert risk_tile.headers["content-type"] == "image/png"
    assert risk_tile.content.startswith(b"\x89PNG\r\n\x1a\n")

    export_headers = {
        "geojson": ("application/geo+json", b'"type": "FeatureCollection"'),
        "csv": ("text/csv", b"class_code,class_name"),
        "kml": ("application/vnd.google-earth.kml+xml", b"<kml"),
        "shp": ("application/zip", b"PK"),
    }
    for export_format, (content_type, marker) in export_headers.items():
        exported = client.get(
            f"/api/v1/analyses/{analysis_a}/export",
            headers=auth_headers,
            params={"format": export_format},
        )
        assert exported.status_code == 200, (export_format, exported.text)
        assert exported.headers["content-type"].startswith(content_type)
        assert "attachment" in exported.headers["content-disposition"]
        assert marker in exported.content

    geojson_body = client.get(
        f"/api/v1/analyses/{analysis_a}/export?format=geojson", headers=auth_headers
    ).json()
    assert geojson_body["type"] == "FeatureCollection"
    assert len(geojson_body["features"]) >= 4

    csv_rows = list(
        csv.reader(
            io.StringIO(
                client.get(f"/api/v1/analyses/{analysis_a}/export?format=csv", headers=auth_headers).text
            )
        )
    )
    assert csv_rows[0] == [
        "class_code",
        "class_name",
        "area_m2",
        "confidence",
        "geometry_wkt",
    ]
    assert len(csv_rows) == len(geojson_body["features"]) + 1

    kml_root = ET.fromstring(
        client.get(f"/api/v1/analyses/{analysis_a}/export?format=kml", headers=auth_headers).text
    )
    assert kml_root.tag.endswith("kml")

    zip_bytes = client.get(f"/api/v1/analyses/{analysis_a}/export?format=shp", headers=auth_headers).content
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
        names = set(archive.namelist())
        assert {"detections.shp", "detections.shx", "detections.dbf", "detections.prj"} <= names
        reader = shapefile.Reader(
            shp=io.BytesIO(archive.read("detections.shp")),
            shx=io.BytesIO(archive.read("detections.shx")),
            dbf=io.BytesIO(archive.read("detections.dbf")),
        )
        assert len(reader) == len(geojson_body["features"])

    report = client.post("/api/v1/reports", headers=auth_headers, json={"parcel_id": parcel_id})
    assert report.status_code == 200, report.text
    assert report.headers["content-type"].startswith("application/pdf")
    assert "attachment" in report.headers["content-disposition"]
    assert report.content.startswith(b"%PDF-")
    assert b"water_pct=8.4" in report.content

    # H4 media stream is a stub until step 13.
    missing_media = client.get(f"/api/v1/media/{uuid4()}/stream.m3u8", headers=auth_headers)
    assert missing_media.status_code == 404


def test_planned_flight_is_pending_and_has_null_kpis(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    scene = _create_scene(client, auth_headers, with_flights=False)
    parcel_id = scene["parcel_id"]
    farm_id = scene["farm_id"]
    planned = client.post(
        "/api/v1/flights",
        headers=auth_headers,
        json={
            "parcel_id": parcel_id,
            "flown_at": "2026-06-01T09:00:00Z",
            "type": "routine",
            "altitude_m": 80,
        },
    )
    assert planned.status_code == 201, planned.text

    timeline = _timeline(client, auth_headers, parcel_id)
    assert len(timeline["items"]) == 1
    item = timeline["items"][0]
    assert item["orthomosaic_id"] is None
    assert item["analysis_status"] == "pending"
    assert item["analysis"] is None

    stats = client.get(f"/api/v1/parcels/{parcel_id}/stats", headers=auth_headers).json()
    assert stats["items"][0]["water_pct"] is None
    assert stats["items"][0]["gap_pct"] is None

    summary = client.get(f"/api/v1/farms/{farm_id}/summary", headers=auth_headers).json()
    assert summary["items"][0]["water_pct"] is None
    assert summary["items"][0]["gap_pct"] is None


def test_weather_reads_persisted_events(
    client: TestClient,
    auth_headers: dict[str, str],
    test_database: object,
) -> None:
    scene = _create_scene(client, auth_headers, with_flights=False)
    farm_id = scene["farm_id"]

    async def _insert() -> None:
        engine = create_async_engine(str(test_database.url))
        sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with sessionmaker() as session:
                session.add(
                    WeatherEvent(
                        farm_id=UUID(farm_id),
                        start_at=datetime(2026, 7, 1, 9, 0, tzinfo=UTC),
                        end_at=datetime(2026, 7, 1, 10, 0, tzinfo=UTC),
                        precip_mm=11.5,
                        source="test",
                    )
                )
                await session.commit()
        finally:
            await engine.dispose()

    asyncio.run(_insert())

    response = client.get(f"/api/v1/farms/{farm_id}/weather", headers=auth_headers)
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["rainfall_mm"] == 11.5
    assert items[0]["recorded_at"].startswith("2026-07-01T09:00:00")


def test_persisted_results_take_precedence(
    client: TestClient,
    auth_headers: dict[str, str],
    test_database: object,
) -> None:
    scene = _create_scene(client, auth_headers)
    parcel_id = scene["parcel_id"]
    first_flight_id = scene["flight_ids"][0]
    ortho_id = uuid7()
    analysis_id = uuid7()
    detection_id = uuid7()
    boundary = _square_geojson(50.0)["coordinates"][0]  # type: ignore[index]
    lons = [point[0] for point in boundary]
    lats = [point[1] for point in boundary]

    async def _insert() -> None:
        engine = create_async_engine(str(test_database.url))
        sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with sessionmaker() as session:
                session.add(
                    Orthomosaic(
                        id=ortho_id,
                        flight_id=UUID(first_flight_id),
                        status="succeeded",
                        crs="EPSG:32635",
                    )
                )
                await session.flush()
                session.add(
                    AnalysisRun(
                        id=analysis_id,
                        orthomosaic_id=ortho_id,
                        parcel_id=UUID(parcel_id),
                        type="water",
                        analyzer="test",
                        version="0.1",
                        status="succeeded",
                        params={},
                        stats={
                            "water_pct": 1.5,
                            "water_area_m2": 100.0,
                            "water_zones": 1,
                            "gap_pct": 0.5,
                            "veg_cover_pct": 80.0,
                            "weed_pct": 0.2,
                        },
                    )
                )
                await session.flush()
                session.add(
                    Detection(
                        id=detection_id,
                        analysis_run_id=analysis_id,
                        class_name="water",
                        area_m2=100.0,
                        confidence=0.9,
                        geom={"type": "Polygon", "coordinates": [boundary]},
                        bbox_min_lon=min(lons),
                        bbox_min_lat=min(lats),
                        bbox_max_lon=max(lons),
                        bbox_max_lat=max(lats),
                    )
                )
                await session.commit()
        finally:
            await engine.dispose()

    asyncio.run(_insert())

    timeline = _timeline(client, auth_headers, parcel_id)
    first_item = timeline["items"][0]
    assert first_item["orthomosaic_id"] == str(ortho_id)
    assert first_item["analysis_status"] == "succeeded"
    assert first_item["analysis"]["id"] == str(analysis_id)
    assert first_item["analysis"]["water_pct"] == 1.5
    # The other flights stay on the deterministic demo fallback.
    assert timeline["items"][1]["orthomosaic_id"] != str(ortho_id)

    detections = client.get(f"/api/v1/analyses/{analysis_id}/detections.geojson", headers=auth_headers)
    assert detections.status_code == 200, detections.text
    features = detections.json()["features"]
    assert len(features) == 1
    assert features[0]["properties"] == {
        "class_code": 3,
        "area_m2": 100.0,
        "confidence": 0.9,
    }

    stats = client.get(f"/api/v1/parcels/{parcel_id}/stats", headers=auth_headers).json()
    assert stats["items"][0]["water_pct"] == 1.5
    assert stats["items"][1]["water_pct"] == 10.5
