"""Pydantic schemas for the H4 results, media and report endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

# ``FlightOut`` is re-exported through the timeline items below.
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from agridrone.api.v1.schemas import FlightOut


class FarmSummaryItemOut(BaseModel):
    parcel_id: UUID
    water_pct: float | None
    water_trend_pct: float | None
    gap_pct: float | None
    gap_trend_pct: float | None


class FarmSummaryOut(BaseModel):
    farm_id: UUID
    items: list[FarmSummaryItemOut]


class WeatherPointOut(BaseModel):
    recorded_at: datetime
    rainfall_mm: float | None


class FarmWeatherOut(BaseModel):
    farm_id: UUID
    items: list[WeatherPointOut]


AnalysisStatus = Literal["pending", "processing", "succeeded", "failed"]


class AnalysisSummaryOut(BaseModel):
    id: UUID
    status: AnalysisStatus
    water_pct: float | None = None
    water_area_m2: float | None = None
    water_zones: int | None = None
    gap_pct: float | None = None
    veg_cover_pct: float | None = None
    weed_pct: float | None = None


class ParcelTimelineItemOut(BaseModel):
    flight: FlightOut
    orthomosaic_id: UUID | None
    analysis_status: AnalysisStatus
    analysis: AnalysisSummaryOut | None


class ParcelTimelineOut(BaseModel):
    parcel_id: UUID
    items: list[ParcelTimelineItemOut]


class ParcelStatPointOut(BaseModel):
    flight_id: UUID
    recorded_at: datetime
    flight_type: str
    water_pct: float | None
    gap_pct: float | None
    water_area_m2: float | None
    water_zones: int | None
    veg_cover_pct: float | None
    weed_pct: float | None


class ParcelStatsOut(BaseModel):
    parcel_id: UUID
    items: list[ParcelStatPointOut]


class DetectionPropertiesOut(BaseModel):
    class_code: int
    area_m2: float
    confidence: float | None = None


class DetectionFeatureOut(BaseModel):
    type: Literal["Feature"] = "Feature"
    properties: DetectionPropertiesOut
    geometry: dict[str, Any]


class FeatureCollectionOut(BaseModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[DetectionFeatureOut]


class CompareAnalysisOut(BaseModel):
    analysis_id: UUID
    flight_id: UUID
    flown_at: datetime
    flight_type: str
    water_pct: float | None
    gap_pct: float | None
    water_area_m2: float | None


class CompareDeltaOut(BaseModel):
    water_pct: float | None
    gap_pct: float | None
    water_area_m2: float | None


class CompareLayerOut(BaseModel):
    area_m2: float
    zones: int
    geojson: FeatureCollectionOut


class ParcelCompareOut(BaseModel):
    parcel_id: UUID
    a: CompareAnalysisOut
    b: CompareAnalysisOut
    delta: CompareDeltaOut
    appeared: CompareLayerOut
    disappeared: CompareLayerOut
    persistent: CompareLayerOut


class TileJSONOut(BaseModel):
    tilejson: Literal["3.0.0"] = "3.0.0"
    name: str
    description: str | None = None
    attribution: str
    tiles: list[str]
    minzoom: int
    maxzoom: int
    bounds: list[float]
    center: list[float]
    tileSize: int = 256


class RiskMapOut(BaseModel):
    id: UUID
    parcel_id: UUID
    status: Literal["succeeded"] = "succeeded"
    analyses_count: int
    min_frequency: int
    max_frequency: int
    tilejson_url: str


class ReportCreate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    parcel_id: UUID
    analysis_id: UUID | None = None
    date_from: datetime | None = Field(default=None, alias="from")
    date_to: datetime | None = Field(default=None, alias="to")
