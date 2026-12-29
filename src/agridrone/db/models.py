"""SQLAlchemy models for AgriDrone (MySQL 8, JSON geometry + bbox)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from agridrone.core.ids import uuid7
from agridrone.db.base import Base
from agridrone.db.types import UTCDateTime


def _now() -> datetime:
    return datetime.now(UTC)


class CreatedAtMixin:
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now, nullable=False)


class TimestampMixin(CreatedAtMixin):
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now, onupdate=_now, nullable=False)


class Organization(CreatedAtMixin, Base):
    __tablename__ = "organization"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid7)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="Europe/Bucharest", server_default="Europe/Bucharest"
    )


class AppUser(CreatedAtMixin, Base):
    __tablename__ = "app_user"
    __table_args__ = (
        CheckConstraint(
            "role IN ('admin', 'agronomist', 'pilot', 'viewer')",
            name="role",
        ),
        Index("ix_app_user_org_id", "org_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid7)
    org_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organization.id", ondelete="CASCADE"), nullable=False
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="viewer")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Farm(CreatedAtMixin, Base):
    __tablename__ = "farm"
    __table_args__ = (Index("ix_farm_org_id", "org_id"),)

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid7)
    org_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organization.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    location: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class Parcel(TimestampMixin, Base):
    __tablename__ = "parcel"
    __table_args__ = (
        Index("ix_parcel_farm_id", "farm_id"),
        Index(
            "ix_parcel_bbox",
            "bbox_min_lon",
            "bbox_max_lon",
            "bbox_min_lat",
            "bbox_max_lat",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid7)
    farm_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("farm.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    geom: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    bbox_min_lon: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_min_lat: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_max_lon: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_max_lat: Mapped[float] = mapped_column(Float, nullable=False)
    area_ha: Mapped[float] = mapped_column(Float, nullable=False)
    apia_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class SeasonCrop(CreatedAtMixin, Base):
    __tablename__ = "season_crop"
    __table_args__ = (
        UniqueConstraint("parcel_id", "season", name="uq_season_crop_parcel_season"),
        Index("ix_season_crop_parcel_id", "parcel_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid7)
    parcel_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("parcel.id", ondelete="CASCADE"), nullable=False
    )
    season: Mapped[int] = mapped_column(Integer, nullable=False)
    crop: Mapped[str] = mapped_column(String(100), nullable=False)
    sowing_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    target_density_per_ha: Mapped[float | None] = mapped_column(Float, nullable=True)
    row_spacing_m: Mapped[float | None] = mapped_column(Float, nullable=True)


class Flight(CreatedAtMixin, Base):
    __tablename__ = "flight"
    __table_args__ = (
        CheckConstraint(
            "type IN ('post_rain', 'routine', 'reference_dry')",
            name="type",
        ),
        Index("ix_flight_parcel_flown_at", "parcel_id", "flown_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid7)
    parcel_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("parcel.id", ondelete="CASCADE"), nullable=False
    )
    flown_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    type: Mapped[str] = mapped_column(String(20), nullable=False)
    altitude_m: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="planned")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class MediaRejection(CreatedAtMixin, Base):
    __tablename__ = "media_rejection"
    __table_args__ = (Index("ix_media_rejection_flight_id", "flight_id"),)

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid7)
    flight_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("flight.id", ondelete="CASCADE"), nullable=False
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)


class MediaAsset(CreatedAtMixin, Base):
    __tablename__ = "media_asset"
    __table_args__ = (
        UniqueConstraint("flight_id", "sha256", name="uq_media_asset_flight_sha256"),
        Index("ix_media_asset_flight_id", "flight_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid7)
    flight_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("flight.id", ondelete="CASCADE"), nullable=False
    )
    key: Mapped[str] = mapped_column(Text, nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    media_type: Mapped[str] = mapped_column(String(30), nullable=False)
    captured_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    altitude_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    camera_make: Mapped[str | None] = mapped_column(String(100), nullable=True)
    camera_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    thumbnail_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    warnings: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    quality_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_blurry: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="uploaded")


class Orthomosaic(CreatedAtMixin, Base):
    __tablename__ = "orthomosaic"
    __table_args__ = (Index("ix_orthomosaic_flight_id", "flight_id"),)

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid7)
    flight_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("flight.id", ondelete="CASCADE"), nullable=False
    )
    ortho_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    dsm_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    dtm_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    crs: Mapped[str | None] = mapped_column(String(30), nullable=True)
    gsd_cm: Mapped[float | None] = mapped_column(Float, nullable=True)
    bounds: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    footprint: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    report: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="pending")


class AnalysisRun(CreatedAtMixin, Base):
    __tablename__ = "analysis_run"
    __table_args__ = (
        Index("ix_analysis_run_orthomosaic_id", "orthomosaic_id"),
        Index("ix_analysis_run_parcel_id", "parcel_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid7)
    orthomosaic_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("orthomosaic.id", ondelete="CASCADE"), nullable=False
    )
    parcel_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("parcel.id", ondelete="CASCADE"), nullable=False
    )
    type: Mapped[str] = mapped_column(String(30), nullable=False)
    analyzer: Mapped[str] = mapped_column(String(100), nullable=False)
    version: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="queued")
    params: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    stats: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    mask_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    detections_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class Detection(CreatedAtMixin, Base):
    __tablename__ = "detection"
    __table_args__ = (
        Index("ix_detection_analysis_run_id", "analysis_run_id"),
        Index(
            "ix_detection_bbox",
            "bbox_min_lon",
            "bbox_max_lon",
            "bbox_min_lat",
            "bbox_max_lat",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid7)
    analysis_run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("analysis_run.id", ondelete="CASCADE"), nullable=False
    )
    class_name: Mapped[str] = mapped_column(String(30), nullable=False)
    area_m2: Mapped[float] = mapped_column(Float, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    geom: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    bbox_min_lon: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_min_lat: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_max_lon: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_max_lat: Mapped[float] = mapped_column(Float, nullable=False)


class ParcelStat(CreatedAtMixin, Base):
    __tablename__ = "parcel_stat"
    __table_args__ = (
        UniqueConstraint("analysis_run_id", "metric", name="uq_parcel_stat_run_metric"),
        Index("ix_parcel_stat_parcel_id", "parcel_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid7)
    parcel_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("parcel.id", ondelete="CASCADE"), nullable=False
    )
    analysis_run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("analysis_run.id", ondelete="CASCADE"), nullable=False
    )
    metric: Mapped[str] = mapped_column(String(50), nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    measured_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)


class WeatherEvent(CreatedAtMixin, Base):
    __tablename__ = "weather_event"
    __table_args__ = (Index("ix_weather_event_farm_start", "farm_id", "start_at"),)

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid7)
    farm_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("farm.id", ondelete="CASCADE"), nullable=False
    )
    start_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    end_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    precip_mm: Mapped[float] = mapped_column(Float, nullable=False)
    source: Mapped[str] = mapped_column(String(100), nullable=False)


class Mission(TimestampMixin, Base):
    __tablename__ = "mission"
    __table_args__ = (
        Index("ix_mission_parcel_id", "parcel_id"),
        Index("ix_mission_status", "status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid7)
    parcel_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("parcel.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="draft")
    altitude_m: Mapped[float] = mapped_column(Float, nullable=False)
    speed_ms: Mapped[float] = mapped_column(Float, nullable=False)
    gimbal_pitch_deg: Mapped[float] = mapped_column(Float, nullable=False)
    capture_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="hover")
    params: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    plan: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    lines: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    estimates: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    gsd_cm: Mapped[float] = mapped_column(Float, nullable=False)
    path_length_m: Mapped[float] = mapped_column(Float, nullable=False)


class MissionRun(TimestampMixin, Base):
    __tablename__ = "mission_run"
    __table_args__ = (
        Index("ix_mission_run_mission_id", "mission_id"),
        Index("ix_mission_run_flight_id", "flight_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid7)
    mission_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("mission.id", ondelete="CASCADE"), nullable=False
    )
    flight_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("flight.id", ondelete="SET NULL"), nullable=True
    )
    pilot: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="in_progress")
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_point_index: Mapped[int | None] = mapped_column(Integer, nullable=True)


class MissionRunEvent(CreatedAtMixin, Base):
    __tablename__ = "mission_run_event"
    __table_args__ = (
        Index("ix_mission_run_event_run_id", "run_id"),
        UniqueConstraint("event_id", name="uq_mission_run_event_event_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid7)
    run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("mission_run.id", ondelete="CASCADE"), nullable=False
    )
    event_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    point_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    event_time: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
