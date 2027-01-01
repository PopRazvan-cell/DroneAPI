"""Unit tests for the deterministic H4 demo helpers."""

from __future__ import annotations

import io
from datetime import UTC, datetime

from PIL import Image

from agridrone.api.v1.results_demo import (
    compare_water_features,
    demo_analysis_id,
    demo_analysis_metrics,
    demo_orthomosaic_id,
    demo_profile,
    demo_risk_map_id,
    synthetic_detections,
    synthetic_weather_events,
)
from agridrone.api.v1.results_export import build_report_pdf
from agridrone.api.v1.results_tiles import render_tile_png

_PARCEL = {
    "type": "Polygon",
    "coordinates": [
        [
            [27.09811003, 44.54909807],
            [27.10189003, 44.54909807],
            [27.10189003, 44.5509019],
            [27.09811003, 44.5509019],
            [27.09811003, 44.54909807],
        ]
    ],
}


def test_ids_and_profiles_are_deterministic() -> None:
    flight_id = "33333333-3333-4333-8333-333333333331"
    from uuid import UUID

    parsed = UUID(flight_id)
    assert demo_orthomosaic_id(parsed) == demo_orthomosaic_id(parsed)
    assert demo_analysis_id(parsed) != demo_orthomosaic_id(parsed)
    assert demo_risk_map_id(parsed) != demo_analysis_id(parsed)

    dry = demo_profile("reference_dry")
    wet = demo_profile("post_rain", 0)
    receding = demo_profile("post_rain", 1)
    assert dry.water_pct == 4.2
    assert wet.water_pct == 10.5
    assert receding.water_pct == 8.4
    assert demo_profile("routine").key == "routine"

    metrics = demo_analysis_metrics(wet, 3.53)
    assert metrics["water_pct"] == 10.5
    assert abs(metrics["water_area_m2"] - 3706.5) < 0.1
    assert metrics["water_zones"] == 7


def test_synthetic_detections_cover_all_classes_inside_parcel() -> None:
    profile = demo_profile("post_rain", 1)
    features = synthetic_detections(_PARCEL, 5.0437, profile)
    codes = {feature["properties"]["class_code"] for feature in features}
    assert codes == {3, 4, 5, 6}
    water_area = sum(
        feature["properties"]["area_m2"] for feature in features if feature["properties"]["class_code"] == 3
    )
    assert abs(water_area - round(50437 * profile.water_pct / 100.0, 1)) < 1.0
    for feature in features:
        assert feature["type"] == "Feature"
        assert feature["geometry"]["type"] in {"Polygon", "MultiPolygon"}
        min_lon = 27.095
        max_lon = 27.105
        min_lat = 44.545
        max_lat = 44.555
        for polygon in feature["geometry"]["coordinates"]:
            for lon, lat in polygon:
                assert min_lon <= lon <= max_lon
                assert min_lat <= lat <= max_lat


def test_compare_water_features_produces_diffs() -> None:
    dry = synthetic_detections(_PARCEL, 5.0437, demo_profile("reference_dry"))
    wet = synthetic_detections(_PARCEL, 5.0437, demo_profile("post_rain", 0))
    result = compare_water_features(_PARCEL, dry, wet)
    assert result["appeared"]["area_m2"] > 0
    assert result["appeared"]["zones"] > 0
    assert result["persistent"]["area_m2"] > 0
    assert result["disappeared"]["area_m2"] >= 0


def test_synthetic_weather_matches_retreat_curve() -> None:
    events = synthetic_weather_events(
        [
            (datetime(2026, 5, 10, 8, tzinfo=UTC), "reference_dry"),
            (datetime(2026, 5, 18, 9, tzinfo=UTC), "post_rain"),
            (datetime(2026, 5, 23, 9, tzinfo=UTC), "post_rain"),
        ]
    )
    assert [event[0] for event in events] == [
        datetime(2026, 5, 12, 9, tzinfo=UTC),
        datetime(2026, 5, 17, 9, tzinfo=UTC),
        datetime(2026, 5, 20, 9, tzinfo=UTC),
    ]
    assert [event[1] for event in events] == [3.4, 22.8, 14.6]
    assert synthetic_weather_events([]) == []


def test_tile_png_and_report_pdf_are_valid() -> None:
    png = render_tile_png("ortho", 15, 18850, 11844)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    image = Image.open(io.BytesIO(png))
    assert image.size == (256, 256)
    assert image.mode == "RGBA"

    for layer in ("dsm", "mask", "prob_water", "risk"):
        assert render_tile_png(layer, 15, 18850, 11844).startswith(b"\x89PNG")

    pdf = build_report_pdf(["AgriDrone - Raport", "Parcela: Test (apă)", "water_pct=8.4"])
    assert pdf.startswith(b"%PDF-1.4")
    assert pdf.rstrip().endswith(b"%%EOF")
    assert b"water_pct=8.4" in pdf
