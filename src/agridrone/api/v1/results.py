"""H4 results, tiles, detections, charts, exports and reports endpoints.

Until the processing pipeline (steps 10–11) persists real results, these endpoints
serve deterministic demo analyses derived from the persisted flights/parcels. Real
``orthomosaic``/``analysis_run``/``detection``/``parcel_stat``/``weather_event`` rows
take precedence whenever they exist.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agridrone.api.deps import CurrentUserDep, DbDep, SettingsDep
from agridrone.api.v1.results_demo import (
    DemoProfile,
    compare_water_features,
    demo_analysis_id,
    demo_analysis_metrics,
    demo_orthomosaic_id,
    demo_profile,
    demo_risk_map_id,
    synthetic_detections,
    synthetic_weather_events,
)
from agridrone.api.v1.results_export import (
    build_report_pdf,
    export_csv_bytes,
    export_geojson_bytes,
    export_kml_bytes,
    export_shapefile_zip_bytes,
)
from agridrone.api.v1.results_schemas import (
    AnalysisStatus,
    AnalysisSummaryOut,
    CompareAnalysisOut,
    CompareDeltaOut,
    CompareLayerOut,
    DetectionFeatureOut,
    DetectionPropertiesOut,
    FarmSummaryItemOut,
    FarmSummaryOut,
    FarmWeatherOut,
    FeatureCollectionOut,
    ParcelCompareOut,
    ParcelStatPointOut,
    ParcelStatsOut,
    ParcelTimelineItemOut,
    ParcelTimelineOut,
    ReportCreate,
    RiskMapOut,
    TileJSONOut,
    WeatherPointOut,
)
from agridrone.api.v1.results_tiles import render_tile_png
from agridrone.api.v1.schemas import FlightOut
from agridrone.core.classes import CLASS_DEFINITIONS
from agridrone.core.errors import ForbiddenError, InvalidInputError, NotFoundError, NotImplementedFeatureError
from agridrone.db.models import (
    AnalysisRun,
    Detection,
    Farm,
    Flight,
    MediaAsset,
    Orthomosaic,
    Parcel,
    ParcelStat,
    WeatherEvent,
)

router = APIRouter(tags=["results"])

_ORTHO_LAYERS = ("ortho", "dsm", "mask", "prob_water")
_ALLOWED_METRICS = {
    "parcel_area_m2",
    "water_area_m2",
    "water_pct",
    "water_zones",
    "water_max_zone_m2",
    "wet_soil_pct",
    "veg_cover_pct",
    "gap_area_m2",
    "gap_pct",
    "gap_zones",
    "gap_max_zone_m2",
    "weed_pct",
    "plants_per_ha",
    "rows_detected",
}
_CLASS_CODE_BY_NAME = {definition.class_name: int(definition.code) for definition in CLASS_DEFINITIONS}
_TILE_TTL_SECONDS = 3600
_SIGNED_URL_TTL = 900


class GeoJSONResponse(JSONResponse):
    media_type = "application/geo+json"


class PNGResponse(Response):
    media_type = "image/png"


class PDFResponse(Response):
    media_type = "application/pdf"


@dataclass(slots=True)
class ResolvedParcelResult:
    flight: Flight
    parcel: Parcel
    orthomosaic_id: UUID | None
    orthomosaic: Orthomosaic | None
    analysis_id: UUID | None
    analysis_status: AnalysisStatus
    analysis: AnalysisSummaryOut | None
    metrics: dict[str, Any]
    profile: DemoProfile | None
    analysis_run: AnalysisRun | None


@dataclass(slots=True)
class ResolvedOrthomosaic:
    id: UUID
    org_id: UUID
    parcel: Parcel
    flight: Flight | None
    real: Orthomosaic | None


@dataclass(slots=True)
class ResolvedAnalysis:
    id: UUID
    org_id: UUID
    parcel: Parcel
    flight: Flight
    analysis_run: AnalysisRun | None
    profile: DemoProfile | None
    metrics: dict[str, Any]


@dataclass(slots=True)
class ResolvedRiskMap:
    id: UUID
    org_id: UUID
    parcel: Parcel


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _float_or_none(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _int_or_none(value: Any) -> int | None:
    number = _float_or_none(value)
    if number is None:
        return None
    return round(number)


def _map_analysis_status(status: str) -> AnalysisStatus:
    normalized = status.lower()
    if normalized in {"queued", "pending", "created"}:
        return "pending"
    if normalized in {"running", "processing"}:
        return "processing"
    if normalized in {"succeeded", "completed", "success"}:
        return "succeeded"
    if normalized in {"failed", "error"}:
        return "failed"
    return "pending"


def _summary_from_metrics(
    analysis_id: UUID,
    status: AnalysisStatus,
    metrics: dict[str, Any],
) -> AnalysisSummaryOut:
    return AnalysisSummaryOut(
        id=analysis_id,
        status=status,
        water_pct=_float_or_none(metrics.get("water_pct")),
        water_area_m2=_float_or_none(metrics.get("water_area_m2")),
        water_zones=_int_or_none(metrics.get("water_zones")),
        gap_pct=_float_or_none(metrics.get("gap_pct")),
        veg_cover_pct=_float_or_none(metrics.get("veg_cover_pct")),
        weed_pct=_float_or_none(metrics.get("weed_pct")),
    )


async def _get_farm(db: AsyncSession, farm_id: UUID, org_id: UUID) -> Farm:
    farm = await db.scalar(select(Farm).where(Farm.id == farm_id, Farm.org_id == org_id))
    if farm is None:
        raise NotFoundError("Farm not found")
    return farm


async def _get_parcel(db: AsyncSession, parcel_id: UUID, org_id: UUID) -> Parcel:
    parcel = await db.scalar(
        select(Parcel)
        .join(Farm, Parcel.farm_id == Farm.id)
        .where(Parcel.id == parcel_id, Farm.org_id == org_id)
    )
    if parcel is None:
        raise NotFoundError("Parcel not found")
    return parcel


async def _flights_for_parcel(db: AsyncSession, parcel_id: UUID) -> list[Flight]:
    rows = await db.scalars(
        select(Flight).where(Flight.parcel_id == parcel_id).order_by(Flight.flown_at, Flight.id)
    )
    return list(rows.all())


def _profile_for_position(flights: list[Flight], flight_id: UUID) -> DemoProfile:
    post_rain_ordinal = 0
    for flight in flights:
        if flight.id == flight_id:
            return demo_profile(flight.type, post_rain_ordinal)
        if flight.type == "post_rain":
            post_rain_ordinal += 1
    return demo_profile("routine")


async def _profile_for_flight(db: AsyncSession, flight: Flight) -> DemoProfile:
    flights = await _flights_for_parcel(db, flight.parcel_id)
    return _profile_for_position(flights, flight.id)


async def _real_metrics(db: AsyncSession, run: AnalysisRun) -> dict[str, Any]:
    metrics: dict[str, Any] = dict(run.stats) if isinstance(run.stats, dict) else {}
    stats_rows = await db.scalars(
        select(ParcelStat).where(ParcelStat.analysis_run_id == run.id).order_by(ParcelStat.measured_at)
    )
    for row in stats_rows.all():
        metrics[row.metric] = row.value
    return metrics


async def _resolve_parcel_results(
    db: AsyncSession,
    parcel: Parcel,
    flights: list[Flight] | None = None,
) -> list[ResolvedParcelResult]:
    ordered_flights = flights if flights is not None else await _flights_for_parcel(db, parcel.id)

    orthomosaics_by_flight: dict[UUID, Orthomosaic] = {}
    if ordered_flights:
        rows = await db.scalars(
            select(Orthomosaic).where(Orthomosaic.flight_id.in_([flight.id for flight in ordered_flights]))
        )
        for ortho in rows.all():
            current = orthomosaics_by_flight.get(ortho.flight_id)
            if current is None:
                orthomosaics_by_flight[ortho.flight_id] = ortho
                continue
            current_key = (current.status == "succeeded", current.created_at)
            candidate_key = (ortho.status == "succeeded", ortho.created_at)
            if candidate_key >= current_key:
                orthomosaics_by_flight[ortho.flight_id] = ortho

    runs_by_ortho: dict[UUID, list[AnalysisRun]] = {}
    if orthomosaics_by_flight:
        runs = await db.scalars(
            select(AnalysisRun)
            .where(AnalysisRun.orthomosaic_id.in_(list({o.id for o in orthomosaics_by_flight.values()})))
            .order_by(AnalysisRun.created_at, AnalysisRun.id)
        )
        for run in runs.all():
            runs_by_ortho.setdefault(run.orthomosaic_id, []).append(run)

    results: list[ResolvedParcelResult] = []
    post_rain_ordinal = 0
    for flight in ordered_flights:
        ordinal_for_flight = post_rain_ordinal
        if flight.type == "post_rain":
            post_rain_ordinal += 1

        real_ortho = orthomosaics_by_flight.get(flight.id)
        if real_ortho is not None:
            real_runs = runs_by_ortho.get(real_ortho.id, [])
            latest_run = real_runs[-1] if real_runs else None
            if latest_run is None:
                ortho_status = _map_analysis_status(real_ortho.status)
                analysis_status: AnalysisStatus = "failed" if ortho_status == "failed" else "pending"
                results.append(
                    ResolvedParcelResult(
                        flight=flight,
                        parcel=parcel,
                        orthomosaic_id=real_ortho.id,
                        orthomosaic=real_ortho,
                        analysis_id=None,
                        analysis_status=analysis_status,
                        analysis=None,
                        metrics={},
                        profile=None,
                        analysis_run=None,
                    )
                )
                continue

            analysis_status = _map_analysis_status(latest_run.status)
            merged_metrics: dict[str, Any] = {}
            for run in real_runs:
                if _map_analysis_status(run.status) == "succeeded":
                    merged_metrics.update(await _real_metrics(db, run))
            summary = (
                _summary_from_metrics(latest_run.id, analysis_status, merged_metrics)
                if analysis_status == "succeeded"
                else None
            )
            results.append(
                ResolvedParcelResult(
                    flight=flight,
                    parcel=parcel,
                    orthomosaic_id=real_ortho.id,
                    orthomosaic=real_ortho,
                    analysis_id=latest_run.id,
                    analysis_status=analysis_status,
                    analysis=summary,
                    metrics=merged_metrics,
                    profile=None,
                    analysis_run=latest_run,
                )
            )
            continue

        if flight.status == "succeeded":
            profile = demo_profile(flight.type, ordinal_for_flight)
            metrics = demo_analysis_metrics(profile, parcel.area_ha)
            analysis_id = demo_analysis_id(flight.id)
            results.append(
                ResolvedParcelResult(
                    flight=flight,
                    parcel=parcel,
                    orthomosaic_id=demo_orthomosaic_id(flight.id),
                    orthomosaic=None,
                    analysis_id=analysis_id,
                    analysis_status="succeeded",
                    analysis=_summary_from_metrics(analysis_id, "succeeded", metrics),
                    metrics=metrics,
                    profile=profile,
                    analysis_run=None,
                )
            )
        else:
            results.append(
                ResolvedParcelResult(
                    flight=flight,
                    parcel=parcel,
                    orthomosaic_id=None,
                    orthomosaic=None,
                    analysis_id=None,
                    analysis_status="pending",
                    analysis=None,
                    metrics={},
                    profile=None,
                    analysis_run=None,
                )
            )
    return results


async def _resolve_orthomosaic(
    db: AsyncSession,
    orthomosaic_id: UUID,
    *,
    org_id: UUID | None = None,
) -> ResolvedOrthomosaic:
    real_query = (
        select(Orthomosaic, Flight, Parcel, Farm)
        .join(Flight, Orthomosaic.flight_id == Flight.id)
        .join(Parcel, Flight.parcel_id == Parcel.id)
        .join(Farm, Parcel.farm_id == Farm.id)
        .where(Orthomosaic.id == orthomosaic_id)
    )
    if org_id is not None:
        real_query = real_query.where(Farm.org_id == org_id)
    real = (await db.execute(real_query)).first()
    if real is not None:
        ortho, flight, parcel, farm = real
        return ResolvedOrthomosaic(
            id=ortho.id,
            org_id=farm.org_id,
            parcel=parcel,
            flight=flight,
            real=ortho,
        )

    query = (
        select(Flight, Parcel, Farm)
        .join(Parcel, Flight.parcel_id == Parcel.id)
        .join(Farm, Parcel.farm_id == Farm.id)
    )
    if org_id is not None:
        query = query.where(Farm.org_id == org_id)
    rows = await db.execute(query)
    for flight, parcel, farm in rows.all():
        if flight.status == "succeeded" and demo_orthomosaic_id(flight.id) == orthomosaic_id:
            return ResolvedOrthomosaic(
                id=orthomosaic_id,
                org_id=farm.org_id,
                parcel=parcel,
                flight=flight,
                real=None,
            )
    raise NotFoundError("Orthomosaic not found")


async def _resolve_analysis(
    db: AsyncSession,
    analysis_id: UUID,
    *,
    org_id: UUID | None = None,
) -> ResolvedAnalysis:
    real_query = (
        select(AnalysisRun, Flight, Parcel, Farm)
        .join(Orthomosaic, AnalysisRun.orthomosaic_id == Orthomosaic.id)
        .join(Flight, Orthomosaic.flight_id == Flight.id)
        .join(Parcel, Flight.parcel_id == Parcel.id)
        .join(Farm, Parcel.farm_id == Farm.id)
        .where(AnalysisRun.id == analysis_id)
    )
    if org_id is not None:
        real_query = real_query.where(Farm.org_id == org_id)
    real = (await db.execute(real_query)).first()
    if real is not None:
        run, flight, parcel, farm = real
        metrics = await _real_metrics(db, run)
        return ResolvedAnalysis(
            id=run.id,
            org_id=farm.org_id,
            parcel=parcel,
            flight=flight,
            analysis_run=run,
            profile=None,
            metrics=metrics,
        )

    query = (
        select(Flight, Parcel, Farm)
        .join(Parcel, Flight.parcel_id == Parcel.id)
        .join(Farm, Parcel.farm_id == Farm.id)
    )
    if org_id is not None:
        query = query.where(Farm.org_id == org_id)
    rows = await db.execute(query)
    for flight, parcel, farm in rows.all():
        if flight.status == "succeeded" and demo_analysis_id(flight.id) == analysis_id:
            profile = await _profile_for_flight(db, flight)
            metrics = demo_analysis_metrics(profile, parcel.area_ha)
            return ResolvedAnalysis(
                id=analysis_id,
                org_id=farm.org_id,
                parcel=parcel,
                flight=flight,
                analysis_run=None,
                profile=profile,
                metrics=metrics,
            )
    raise NotFoundError("Analysis not found")


async def _resolve_risk_map(
    db: AsyncSession,
    risk_map_id: UUID,
    *,
    org_id: UUID | None = None,
) -> ResolvedRiskMap:
    query = select(Parcel, Farm).join(Farm, Parcel.farm_id == Farm.id)
    if org_id is not None:
        query = query.where(Farm.org_id == org_id)
    rows = await db.execute(query)
    for parcel, farm in rows.all():
        if demo_risk_map_id(parcel.id) == risk_map_id:
            return ResolvedRiskMap(id=risk_map_id, org_id=farm.org_id, parcel=parcel)
    raise NotFoundError("Risk map not found")


async def _real_detection_features(db: AsyncSession, analysis_run_id: UUID) -> list[dict[str, Any]]:
    rows = await db.scalars(
        select(Detection).where(Detection.analysis_run_id == analysis_run_id).order_by(Detection.id)
    )
    features: list[dict[str, Any]] = []
    for detection in rows.all():
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "class_code": _CLASS_CODE_BY_NAME.get(detection.class_name, 0),
                    "area_m2": round(float(detection.area_m2), 1),
                    "confidence": (
                        None if detection.confidence is None else round(float(detection.confidence), 4)
                    ),
                },
                "geometry": detection.geom,
            }
        )
    return features


async def _analysis_features(db: AsyncSession, resolved: ResolvedAnalysis) -> list[dict[str, Any]]:
    if resolved.analysis_run is not None:
        return await _real_detection_features(db, resolved.analysis_run.id)
    if resolved.profile is not None:
        return synthetic_detections(resolved.parcel.geom, resolved.parcel.area_ha, resolved.profile)
    return []


def _parse_class_filter(class_filter: str | None) -> int | None:
    if class_filter is None:
        return None
    candidate = class_filter.strip()
    for definition in CLASS_DEFINITIONS:
        if candidate == definition.class_name or candidate == str(int(definition.code)):
            return int(definition.code)
    raise InvalidInputError(f"Unknown class: {class_filter}")


def _feature_collection(features: list[dict[str, Any]]) -> FeatureCollectionOut:
    return FeatureCollectionOut(
        features=[
            DetectionFeatureOut(
                properties=DetectionPropertiesOut(
                    class_code=int(feature["properties"]["class_code"]),
                    area_m2=float(feature["properties"]["area_m2"]),
                    confidence=(
                        None
                        if feature["properties"].get("confidence") is None
                        else float(feature["properties"]["confidence"])
                    ),
                ),
                geometry=feature["geometry"],
            )
            for feature in features
        ]
    )


def _timeline_item(result: ResolvedParcelResult) -> ParcelTimelineItemOut:
    return ParcelTimelineItemOut(
        flight=FlightOut.model_validate(result.flight),
        orthomosaic_id=result.orthomosaic_id,
        analysis_status=result.analysis_status,
        analysis=result.analysis,
    )


def _tile_signing_key(
    secret: str,
    org_id: UUID,
    kind: str,
    resource_id: UUID,
    layer: str,
    expires: int,
) -> str:
    message = f"{org_id}:{kind}:{resource_id}:{layer}:{expires}".encode()
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def _signed_tile_query(
    secret: str,
    org_id: UUID,
    kind: str,
    resource_id: UUID,
    layer: str,
) -> str:
    expires = int(time.time()) + _TILE_TTL_SECONDS
    signature = _tile_signing_key(secret, org_id, kind, resource_id, layer, expires)
    return f"layer={layer}&exp={expires}&sig={signature}"


def _tilejson_for(
    *,
    org_id: UUID,
    kind: str,
    resource_id: UUID,
    layer: str,
    name: str,
    bounds: list[float],
    secret: str,
    tile_path: str,
) -> TileJSONOut:
    signed_query = _signed_tile_query(secret, org_id, kind, resource_id, layer)
    center_lon = (bounds[0] + bounds[2]) / 2.0
    center_lat = (bounds[1] + bounds[3]) / 2.0
    return TileJSONOut(
        name=name,
        description="Demo raster layer generated by the H4 stubs until the pipeline produces COGs.",
        attribution="AgriDrone demo",
        tiles=[f"{tile_path}?{signed_query}"],
        minzoom=14,
        maxzoom=20,
        bounds=bounds,
        center=[round(center_lon, 7), round(center_lat, 7), 16],
    )


def _parcel_bounds(parcel: Parcel) -> list[float]:
    return [
        float(parcel.bbox_min_lon),
        float(parcel.bbox_min_lat),
        float(parcel.bbox_max_lon),
        float(parcel.bbox_max_lat),
    ]


def _validate_tile_coords(z: int, x: int, y: int) -> None:
    if z < 0 or z > 22 or x < 0 or y < 0 or x >= 2**z or y >= 2**z:
        raise InvalidInputError("Invalid tile coordinates")


def _authorize_tile(
    request: Request,
    settings: SettingsDep,
    *,
    org_id: UUID,
    kind: str,
    resource_id: UUID,
    layer: str,
    exp: int | None,
    sig: str | None,
) -> None:
    if exp is not None and sig:
        expected = _tile_signing_key(
            settings.secret_key.get_secret_value(),
            org_id,
            kind,
            resource_id,
            layer,
            exp,
        )
        if exp >= int(time.time()) and hmac.compare_digest(expected, sig):
            return
    if settings.is_dev:
        header = request.headers.get("authorization", "")
        expected_header = f"Bearer {settings.dev_token.get_secret_value()}"
        if hmac.compare_digest(header, expected_header):
            return
    raise ForbiddenError("Invalid or expired tile URL")


# ---------------------------------------------------------------------------------------
# Farm summary / weather
# ---------------------------------------------------------------------------------------


@router.get("/farms/{farm_id}/summary", response_model=FarmSummaryOut)
async def get_farm_summary(
    farm_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
) -> FarmSummaryOut:
    await _get_farm(db, farm_id, current_user.org_id)
    parcels = await db.scalars(
        select(Parcel).where(Parcel.farm_id == farm_id).order_by(Parcel.name, Parcel.id)
    )
    items: list[FarmSummaryItemOut] = []
    for parcel in parcels.all():
        results = await _resolve_parcel_results(db, parcel)
        succeeded = [
            result
            for result in results
            if result.analysis_status == "succeeded" and result.analysis is not None
        ]
        if not succeeded:
            items.append(
                FarmSummaryItemOut(
                    parcel_id=parcel.id,
                    water_pct=None,
                    water_trend_pct=None,
                    gap_pct=None,
                    gap_trend_pct=None,
                )
            )
            continue
        latest = succeeded[-1].analysis
        previous = succeeded[-2].analysis if len(succeeded) >= 2 else None
        assert latest is not None
        water_pct = latest.water_pct
        gap_pct = latest.gap_pct
        water_trend = (
            round(latest.water_pct - previous.water_pct, 2)
            if previous is not None and previous.water_pct is not None and latest.water_pct is not None
            else None
        )
        gap_trend = (
            round(latest.gap_pct - previous.gap_pct, 2)
            if previous is not None and previous.gap_pct is not None and latest.gap_pct is not None
            else None
        )
        items.append(
            FarmSummaryItemOut(
                parcel_id=parcel.id,
                water_pct=water_pct,
                water_trend_pct=water_trend,
                gap_pct=gap_pct,
                gap_trend_pct=gap_trend,
            )
        )
    return FarmSummaryOut(farm_id=farm_id, items=items)


@router.get("/farms/{farm_id}/weather", response_model=FarmWeatherOut)
async def get_farm_weather(
    farm_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
    date_from: Annotated[datetime | None, Query(alias="from")] = None,
    date_to: Annotated[datetime | None, Query(alias="to")] = None,
) -> FarmWeatherOut:
    await _get_farm(db, farm_id, current_user.org_id)
    events = list(
        await db.scalars(
            select(WeatherEvent)
            .where(WeatherEvent.farm_id == farm_id)
            .order_by(WeatherEvent.start_at, WeatherEvent.id)
        )
    )
    if events:
        raw_points: list[tuple[datetime, float | None]] = [
            (_as_utc(event.start_at), float(event.precip_mm)) for event in events
        ]
    else:
        flights = list(
            await db.scalars(
                select(Flight)
                .join(Parcel, Flight.parcel_id == Parcel.id)
                .where(Parcel.farm_id == farm_id)
                .order_by(Flight.flown_at, Flight.id)
            )
        )
        raw_points = synthetic_weather_events([(flight.flown_at, flight.type) for flight in flights])

    lower = _as_utc(date_from) if date_from is not None else None
    upper = _as_utc(date_to) if date_to is not None else None
    points = [
        WeatherPointOut(recorded_at=recorded_at, rainfall_mm=amount)
        for recorded_at, amount in raw_points
        if (lower is None or recorded_at >= lower) and (upper is None or recorded_at <= upper)
    ]
    return FarmWeatherOut(farm_id=farm_id, items=points)


# ---------------------------------------------------------------------------------------
# Parcel timeline / stats
# ---------------------------------------------------------------------------------------


@router.get("/parcels/{parcel_id}/timeline", response_model=ParcelTimelineOut)
async def get_parcel_timeline(
    parcel_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
) -> ParcelTimelineOut:
    parcel = await _get_parcel(db, parcel_id, current_user.org_id)
    results = await _resolve_parcel_results(db, parcel)
    return ParcelTimelineOut(
        parcel_id=parcel.id,
        items=[_timeline_item(result) for result in results],
    )


@router.get("/parcels/{parcel_id}/stats", response_model=ParcelStatsOut)
async def get_parcel_stats(
    parcel_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
    metric: str | None = None,
    date_from: Annotated[datetime | None, Query(alias="from")] = None,
    date_to: Annotated[datetime | None, Query(alias="to")] = None,
) -> ParcelStatsOut:
    parcel = await _get_parcel(db, parcel_id, current_user.org_id)
    if metric is not None and metric not in _ALLOWED_METRICS:
        raise InvalidInputError(f"Unknown metric: {metric}")

    lower = _as_utc(date_from) if date_from is not None else None
    upper = _as_utc(date_to) if date_to is not None else None
    results = await _resolve_parcel_results(db, parcel)
    points: list[ParcelStatPointOut] = []
    for result in results:
        recorded_at = _as_utc(result.flight.flown_at)
        if lower is not None and recorded_at < lower:
            continue
        if upper is not None and recorded_at > upper:
            continue
        analysis = result.analysis if result.analysis_status == "succeeded" else None
        points.append(
            ParcelStatPointOut(
                flight_id=result.flight.id,
                recorded_at=recorded_at,
                flight_type=result.flight.type,
                water_pct=analysis.water_pct if analysis else None,
                gap_pct=analysis.gap_pct if analysis else None,
                water_area_m2=analysis.water_area_m2 if analysis else None,
                water_zones=analysis.water_zones if analysis else None,
                veg_cover_pct=analysis.veg_cover_pct if analysis else None,
                weed_pct=analysis.weed_pct if analysis else None,
            )
        )
    return ParcelStatsOut(parcel_id=parcel.id, items=points)


# ---------------------------------------------------------------------------------------
# Detections GeoJSON
# ---------------------------------------------------------------------------------------


@router.get(
    "/analyses/{analysis_id}/detections.geojson",
    response_model=FeatureCollectionOut,
    response_class=GeoJSONResponse,
)
async def get_analysis_detections(
    analysis_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
    class_filter: Annotated[str | None, Query(alias="class")] = None,
) -> FeatureCollectionOut:
    resolved = await _resolve_analysis(db, analysis_id, org_id=current_user.org_id)
    class_code = _parse_class_filter(class_filter)
    features = await _analysis_features(db, resolved)
    if class_code is not None:
        features = [feature for feature in features if int(feature["properties"]["class_code"]) == class_code]
    return _feature_collection(features)


# ---------------------------------------------------------------------------------------
# TileJSON + tiles
# ---------------------------------------------------------------------------------------


@router.get("/orthomosaics/{orthomosaic_id}/tilejson", response_model=TileJSONOut)
async def get_orthomosaic_tilejson(
    orthomosaic_id: UUID,
    db: DbDep,
    settings: SettingsDep,
    current_user: CurrentUserDep,
    layer: Literal["ortho", "dsm", "mask", "prob_water"] = "ortho",
) -> TileJSONOut:
    resolved = await _resolve_orthomosaic(db, orthomosaic_id, org_id=current_user.org_id)
    tile_path = f"/api/v1/orthomosaics/{resolved.id}/tiles/{{z}}/{{x}}/{{y}}.png"
    return _tilejson_for(
        org_id=resolved.org_id,
        kind="orthomosaic",
        resource_id=resolved.id,
        layer=layer,
        name=f"{resolved.parcel.name} — {layer}",
        bounds=_parcel_bounds(resolved.parcel),
        secret=settings.secret_key.get_secret_value(),
        tile_path=tile_path,
    )


@router.get(
    "/orthomosaics/{orthomosaic_id}/tiles/{z}/{x}/{y}.png",
    response_class=PNGResponse,
    responses={200: {"content": {"image/png": {}}}},
)
async def get_orthomosaic_tile(
    orthomosaic_id: UUID,
    z: int,
    x: int,
    y: int,
    request: Request,
    db: DbDep,
    settings: SettingsDep,
    layer: Literal["ortho", "dsm", "mask", "prob_water"] = "ortho",
    exp: int | None = None,
    sig: str | None = None,
) -> Response:
    resolved = await _resolve_orthomosaic(db, orthomosaic_id)
    _authorize_tile(
        request,
        settings,
        org_id=resolved.org_id,
        kind="orthomosaic",
        resource_id=resolved.id,
        layer=layer,
        exp=exp,
        sig=sig,
    )
    _validate_tile_coords(z, x, y)
    return Response(
        content=render_tile_png(layer, z, x, y),
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=300"},
    )


# ---------------------------------------------------------------------------------------
# Compare and risk map
# ---------------------------------------------------------------------------------------


def _metric_float(metrics: dict[str, Any], key: str) -> float | None:
    return _float_or_none(metrics.get(key))


@router.get("/parcels/{parcel_id}/compare", response_model=ParcelCompareOut)
async def compare_parcel_analyses(
    parcel_id: UUID,
    a: UUID,
    b: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
) -> ParcelCompareOut:
    parcel = await _get_parcel(db, parcel_id, current_user.org_id)
    if a == b:
        raise InvalidInputError("a and b must be different analyses")
    resolved_a = await _resolve_analysis(db, a, org_id=current_user.org_id)
    resolved_b = await _resolve_analysis(db, b, org_id=current_user.org_id)
    if resolved_a.parcel.id != parcel.id or resolved_b.parcel.id != parcel.id:
        raise NotFoundError("Analysis not found for this parcel")

    features_a = await _analysis_features(db, resolved_a)
    features_b = await _analysis_features(db, resolved_b)
    comparison = compare_water_features(parcel.geom, features_a, features_b)

    def analysis_out(resolved: ResolvedAnalysis) -> CompareAnalysisOut:
        return CompareAnalysisOut(
            analysis_id=resolved.id,
            flight_id=resolved.flight.id,
            flown_at=_as_utc(resolved.flight.flown_at),
            flight_type=resolved.flight.type,
            water_pct=_metric_float(resolved.metrics, "water_pct"),
            gap_pct=_metric_float(resolved.metrics, "gap_pct"),
            water_area_m2=_metric_float(resolved.metrics, "water_area_m2"),
        )

    out_a = analysis_out(resolved_a)
    out_b = analysis_out(resolved_b)

    def delta(latest: float | None, previous: float | None, digits: int) -> float | None:
        if latest is None or previous is None:
            return None
        return round(latest - previous, digits)

    def layer_out(payload: dict[str, Any]) -> CompareLayerOut:
        return CompareLayerOut(
            area_m2=float(payload["area_m2"]),
            zones=int(payload["zones"]),
            geojson=FeatureCollectionOut.model_validate(payload["geojson"]),
        )

    return ParcelCompareOut(
        parcel_id=parcel.id,
        a=out_a,
        b=out_b,
        delta=CompareDeltaOut(
            water_pct=delta(out_b.water_pct, out_a.water_pct, 2),
            gap_pct=delta(out_b.gap_pct, out_a.gap_pct, 2),
            water_area_m2=delta(out_b.water_area_m2, out_a.water_area_m2, 1),
        ),
        appeared=layer_out(comparison["appeared"]),
        disappeared=layer_out(comparison["disappeared"]),
        persistent=layer_out(comparison["persistent"]),
    )


@router.post("/parcels/{parcel_id}/risk-map", response_model=RiskMapOut)
async def create_parcel_risk_map(
    parcel_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
) -> RiskMapOut:
    parcel = await _get_parcel(db, parcel_id, current_user.org_id)
    results = await _resolve_parcel_results(db, parcel)
    analyses_count = sum(1 for result in results if result.analysis_status == "succeeded")
    risk_map_id = demo_risk_map_id(parcel.id)
    max_frequency = max(1, analyses_count)
    return RiskMapOut(
        id=risk_map_id,
        parcel_id=parcel.id,
        analyses_count=analyses_count,
        min_frequency=0,
        max_frequency=max_frequency,
        tilejson_url=f"/api/v1/risk-maps/{risk_map_id}/tilejson",
    )


@router.get("/risk-maps/{risk_map_id}/tilejson", response_model=TileJSONOut)
async def get_risk_map_tilejson(
    risk_map_id: UUID,
    db: DbDep,
    settings: SettingsDep,
    current_user: CurrentUserDep,
    layer: Literal["risk"] = "risk",
) -> TileJSONOut:
    resolved = await _resolve_risk_map(db, risk_map_id, org_id=current_user.org_id)
    tile_path = f"/api/v1/risk-maps/{resolved.id}/tiles/{{z}}/{{x}}/{{y}}.png"
    return _tilejson_for(
        org_id=resolved.org_id,
        kind="risk_map",
        resource_id=resolved.id,
        layer=layer,
        name=f"{resolved.parcel.name} — risk",
        bounds=_parcel_bounds(resolved.parcel),
        secret=settings.secret_key.get_secret_value(),
        tile_path=tile_path,
    )


@router.get(
    "/risk-maps/{risk_map_id}/tiles/{z}/{x}/{y}.png",
    response_class=PNGResponse,
    responses={200: {"content": {"image/png": {}}}},
)
async def get_risk_map_tile(
    risk_map_id: UUID,
    z: int,
    x: int,
    y: int,
    request: Request,
    db: DbDep,
    settings: SettingsDep,
    layer: Literal["risk"] = "risk",
    exp: int | None = None,
    sig: str | None = None,
) -> Response:
    resolved = await _resolve_risk_map(db, risk_map_id)
    _authorize_tile(
        request,
        settings,
        org_id=resolved.org_id,
        kind="risk_map",
        resource_id=resolved.id,
        layer=layer,
        exp=exp,
        sig=sig,
    )
    _validate_tile_coords(z, x, y)
    return Response(
        content=render_tile_png(layer, z, x, y),
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=300"},
    )


# ---------------------------------------------------------------------------------------
# Exports and reports
# ---------------------------------------------------------------------------------------


@router.get(
    "/analyses/{analysis_id}/export",
    responses={
        200: {
            "content": {
                "application/geo+json": {},
                "application/zip": {},
                "application/vnd.google-earth.kml+xml": {},
                "text/csv": {},
            },
            "description": "Detection export in the requested format",
        }
    },
)
async def export_analysis_detections(
    analysis_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
    format: Literal["geojson", "shp", "kml", "csv"] = "geojson",
) -> Response:
    resolved = await _resolve_analysis(db, analysis_id, org_id=current_user.org_id)
    features = await _analysis_features(db, resolved)
    if format == "geojson":
        content = export_geojson_bytes(features)
        media_type = "application/geo+json"
        filename = f"analysis-{analysis_id}.geojson"
    elif format == "csv":
        content = export_csv_bytes(features)
        media_type = "text/csv; charset=utf-8"
        filename = f"analysis-{analysis_id}.csv"
    elif format == "kml":
        content = export_kml_bytes(features)
        media_type = "application/vnd.google-earth.kml+xml"
        filename = f"analysis-{analysis_id}.kml"
    else:
        content = export_shapefile_zip_bytes(features)
        media_type = "application/zip"
        filename = f"analysis-{analysis_id}.zip"
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post(
    "/reports",
    response_class=PDFResponse,
    responses={200: {"content": {"application/pdf": {}}}},
)
async def create_parcel_report(
    payload: ReportCreate,
    db: DbDep,
    current_user: CurrentUserDep,
) -> Response:
    parcel = await _get_parcel(db, payload.parcel_id, current_user.org_id)
    metrics: dict[str, Any] = {}
    selected_analysis_id: UUID | None = None
    selected_flight: Flight | None = None

    if payload.analysis_id is not None:
        resolved_analysis = await _resolve_analysis(db, payload.analysis_id, org_id=current_user.org_id)
        if resolved_analysis.parcel.id != parcel.id:
            raise NotFoundError("Analysis not found for this parcel")
        metrics = resolved_analysis.metrics
        selected_analysis_id = resolved_analysis.id
        selected_flight = resolved_analysis.flight
    else:
        results = await _resolve_parcel_results(db, parcel)
        lower = _as_utc(payload.date_from) if payload.date_from is not None else None
        upper = _as_utc(payload.date_to) if payload.date_to is not None else None
        candidates = [
            result
            for result in results
            if result.analysis_status == "succeeded"
            and result.analysis_id is not None
            and (lower is None or _as_utc(result.flight.flown_at) >= lower)
            and (upper is None or _as_utc(result.flight.flown_at) <= upper)
        ]
        if candidates:
            latest = candidates[-1]
            metrics = latest.metrics
            selected_analysis_id = latest.analysis_id
            selected_flight = latest.flight

    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "AgriDrone - Raport parcela",
        f"Parcela: {parcel.name}",
        f"Suprafata: {parcel.area_ha:.2f} ha",
        f"Generat: {generated_at}",
    ]
    if selected_analysis_id is not None:
        lines.append(f"Analiza: {selected_analysis_id}")
    if selected_flight is not None:
        lines.append(f"Zbor: {_as_utc(selected_flight.flown_at).isoformat()}")
    lines.append(
        "KPI: "
        f"water_pct={_float_or_none(metrics.get('water_pct'))} "
        f"water_area_m2={_float_or_none(metrics.get('water_area_m2'))} "
        f"water_zones={_int_or_none(metrics.get('water_zones'))} "
        f"gap_pct={_float_or_none(metrics.get('gap_pct'))} "
        f"veg_cover_pct={_float_or_none(metrics.get('veg_cover_pct'))} "
        f"weed_pct={_float_or_none(metrics.get('weed_pct'))}"
    )
    if not metrics:
        lines.append("Nu exista analize in intervalul selectat.")
    pdf = build_report_pdf(lines)
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="agridrone-report-{parcel.id}.pdf"'},
    )


# ---------------------------------------------------------------------------------------
# HLS stub (step 13)
# ---------------------------------------------------------------------------------------


@router.get("/media/{media_id}/stream.m3u8")
async def stream_media_hls_stub(
    media_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
) -> Response:
    asset = await db.scalar(
        select(MediaAsset)
        .join(Flight, MediaAsset.flight_id == Flight.id)
        .join(Parcel, Flight.parcel_id == Parcel.id)
        .join(Farm, Parcel.farm_id == Farm.id)
        .where(MediaAsset.id == media_id, Farm.org_id == current_user.org_id)
    )
    if asset is None:
        raise NotFoundError("Media not found")
    raise NotImplementedFeatureError("HLS streaming arrives with step 13 (media transcoding)")
