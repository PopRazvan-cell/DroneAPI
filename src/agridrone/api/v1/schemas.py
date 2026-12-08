"""Pydantic request/response schemas for the core API."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Page[T](BaseModel):
    items: list[T]
    total: int


class GeoJSONPoint(BaseModel):
    type: Literal["Point"]
    coordinates: list[float]

    @field_validator("coordinates")
    @classmethod
    def _two_coordinates(cls, value: list[float]) -> list[float]:
        if len(value) != 2:
            raise ValueError("Point coordinates must contain longitude and latitude")
        return value


class GeoJSONPolygon(BaseModel):
    type: Literal["Polygon", "MultiPolygon"]
    coordinates: list[Any]


class FarmCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    location: GeoJSONPoint
    notes: str | None = None


class FarmUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    location: GeoJSONPoint | None = None
    notes: str | None = None


class FarmOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    location: dict[str, Any]
    notes: str | None
    created_at: datetime


class ParcelCreate(BaseModel):
    farm_id: UUID
    name: str = Field(min_length=1, max_length=255)
    geom: GeoJSONPolygon
    apia_code: str | None = Field(default=None, max_length=100)
    notes: str | None = None


class ParcelUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    geom: GeoJSONPolygon | None = None
    apia_code: str | None = Field(default=None, max_length=100)
    notes: str | None = None


class ParcelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    farm_id: UUID
    name: str
    geom: dict[str, Any]
    area_ha: float
    apia_code: str | None
    notes: str | None
    created_at: datetime
    updated_at: datetime


class CropCreate(BaseModel):
    season: int = Field(ge=2000, le=2200)
    crop: str = Field(min_length=1, max_length=100)
    sowing_date: date | None = None
    target_density_per_ha: float | None = Field(default=None, gt=0)
    row_spacing_m: float | None = Field(default=None, gt=0)


class CropOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    parcel_id: UUID
    season: int
    crop: str
    sowing_date: date | None
    target_density_per_ha: float | None
    row_spacing_m: float | None
    created_at: datetime


class FlightCreate(BaseModel):
    parcel_id: UUID
    flown_at: datetime
    type: Literal["post_rain", "routine", "reference_dry"]
    altitude_m: float = Field(gt=0, le=500)
    status: str = Field(default="planned", max_length=30)
    notes: str | None = None


class FlightOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    parcel_id: UUID
    flown_at: datetime
    type: str
    altitude_m: float
    status: str
    notes: str | None
    created_at: datetime


class ImportItem(BaseModel):
    name: str
    area_ha: float
    geom: dict[str, Any]


class ImportResult(BaseModel):
    items: list[ImportItem]
    total: int
    committed: int


class UploadSessionOut(BaseModel):
    tus_endpoint: str
    upload_token: str
    max_file_size: int


class MediaOut(BaseModel):
    id: UUID
    flight_id: UUID
    filename: str
    media_type: str
    captured_at: datetime | None
    latitude: float | None
    longitude: float | None
    altitude_m: float | None
    camera_make: str | None
    camera_model: str | None
    quality_score: float | None
    is_blurry: bool
    status: str
    warnings: list[str] | None
    size_bytes: int
    sha256: str
    file_url: str
    thumbnail_url: str | None


class CaptureSummaryOut(BaseModel):
    media_count: int
    photo_count: int
    video_count: int
    rejected_count: int
    rejected_reasons: list[dict[str, Any]]
    capture_start: str | None
    capture_end: str | None
    avg_altitude_m: float | None
    coverage_pct: float
    gps_count: int
    without_gps_count: int
    warning_counts: dict[str, int]
