"""Mission planner, DroneApp mission download and run-reporting APIs (step 14)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Query, Response
from pydantic import AliasChoices, BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agridrone.api.deps import CurrentUserDep, DbDep
from agridrone.api.v1.schemas import Page
from agridrone.core.errors import ConflictError, InvalidInputError, NotFoundError
from agridrone.core.ids import uuid7
from agridrone.db.models import (
    Farm,
    Flight,
    Mission,
    MissionRun,
    MissionRunEvent,
    Parcel,
)
from agridrone.mission.export import export_mission
from agridrone.mission.grid import plan_grid
from agridrone.mission.types import MissionPlan

router = APIRouter(prefix="/missions", tags=["missions"])
runs_router = APIRouter(prefix="/mission-runs", tags=["missions"])


class MissionParamsIn(BaseModel):
    """Planner inputs accepted by preview/create endpoints."""

    model_config = ConfigDict(populate_by_name=True)

    altitude_m: float = Field(default=80.0, gt=0, le=120)
    front_overlap: float = Field(default=0.70, ge=0.0, lt=1.0)
    side_overlap: float = Field(default=0.75, ge=0.0, lt=1.0)
    max_speed_ms: float = Field(
        default=6.0,
        gt=0.0,
        validation_alias=AliasChoices("max_speed_ms", "speed_ms"),
    )
    line_angle_deg: float | None = Field(
        default=None,
        validation_alias=AliasChoices("line_angle_deg", "angle_deg", "angle"),
    )
    buffer_m: float = Field(default=5.0, ge=0.0, le=100.0)
    gimbal_pitch_deg: float = Field(default=-90.0, ge=-90.0, le=20.0)
    capture_mode: Literal["hover", "fly_through"] = "hover"
    usable_flight_min: float = Field(default=18.0, gt=0.0, le=60.0)
    home_reserve_min: float = Field(default=2.0, ge=0.0, lt=18.0)
    turn_penalty_s: float = Field(default=8.0, ge=0.0, le=120.0)
    max_altitude_m: float = Field(default=120.0, gt=0.0, le=120.0)
    max_distance_m: float = Field(default=500.0, gt=0.0)
    min_battery_pct_to_continue: float = Field(default=30.0, ge=0.0, le=100.0)


class MissionPlanRequest(MissionParamsIn):
    parcel_id: UUID
    name: str | None = Field(default=None, max_length=255)


class MissionCreate(MissionPlanRequest):
    """Create and save a mission from planner parameters."""


class MissionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    status: Literal["draft", "ready"] | None = None


class MissionPhotoPointOut(BaseModel):
    index: int
    lon: float
    lat: float
    leg: int


class MissionLegOut(BaseModel):
    index: int
    start_point: int
    end_point: int


class MissionBatterySplitOut(BaseModel):
    battery: int
    first_point: int
    last_point: int


class MissionLineOut(BaseModel):
    leg_index: int
    coordinates: list[list[float]]


class MissionEstimatesOut(BaseModel):
    duration_min: float
    photos: int
    batteries: int


class MissionPlanPreviewOut(BaseModel):
    format_version: int
    parcel_id: str | None
    name: str
    altitude_m: float
    speed_ms: float
    gimbal_pitch_deg: float
    capture_mode: str
    photo_points: list[MissionPhotoPointOut]
    legs: list[MissionLegOut]
    battery_splits: list[MissionBatterySplitOut]
    geofence: dict[str, Any]
    limits: dict[str, Any]
    estimates: MissionEstimatesOut
    lines: list[MissionLineOut]
    gsd_cm: float
    path_length_m: float


class DroneAppMissionOut(BaseModel):
    """Exact ``format_version=1`` mission contract consumed by DroneApp."""

    format_version: int
    mission_id: str
    parcel_id: str
    name: str
    sha256: str
    altitude_m: float
    speed_ms: float
    gimbal_pitch_deg: float
    capture_mode: str
    photo_points: list[MissionPhotoPointOut]
    legs: list[MissionLegOut]
    battery_splits: list[MissionBatterySplitOut]
    geofence: dict[str, Any]
    limits: dict[str, Any]
    estimates: MissionEstimatesOut


class MissionOut(BaseModel):
    id: UUID
    parcel_id: UUID
    name: str
    status: str
    altitude_m: float
    speed_ms: float
    gimbal_pitch_deg: float
    capture_mode: str
    estimates: MissionEstimatesOut
    gsd_cm: float
    sha256: str
    created_at: datetime
    updated_at: datetime


class MissionDetailOut(MissionOut):
    format_version: int
    photo_points: list[MissionPhotoPointOut]
    legs: list[MissionLegOut]
    battery_splits: list[MissionBatterySplitOut]
    geofence: dict[str, Any]
    limits: dict[str, Any]
    lines: list[MissionLineOut]
    params: dict[str, Any]
    path_length_m: float


class MissionRunCreate(BaseModel):
    pilot: str | None = Field(default=None, max_length=255)


class MissionRunStartedOut(BaseModel):
    run_id: UUID
    mission_id: UUID
    flight_id: UUID
    resume_from_index: int | None = None


class MissionRunUpdate(BaseModel):
    status: Literal["completed", "aborted", "partial"]
    last_point_index: int | None = Field(default=None, ge=0)


class MissionRunOut(BaseModel):
    id: UUID
    mission_id: UUID
    flight_id: UUID | None
    pilot: str | None
    status: str
    started_at: datetime
    ended_at: datetime | None
    last_point_index: int | None
    photos_taken: int
    events_count: int


class RunEventIn(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    event_id: UUID
    event_type: str = Field(validation_alias=AliasChoices("type", "event_type"))
    timestamp: datetime | None = Field(default=None, validation_alias=AliasChoices("timestamp", "time", "at"))
    point_index: int | None = Field(
        default=None,
        validation_alias=AliasChoices("point_index", "index", "photo_index"),
    )
    filename: str | None = None


class RunEventsIn(BaseModel):
    events: list[RunEventIn]


class RunEventsOut(BaseModel):
    accepted: int
    duplicates: int
    total: int


async def _get_parcel(db: AsyncSession, parcel_id: UUID, org_id: UUID) -> Parcel:
    parcel = await db.scalar(
        select(Parcel)
        .join(Farm, Parcel.farm_id == Farm.id)
        .where(Parcel.id == parcel_id, Farm.org_id == org_id)
    )
    if parcel is None:
        raise NotFoundError("Parcel not found")
    return parcel


async def _get_mission(db: AsyncSession, mission_id: UUID, org_id: UUID) -> Mission:
    mission = await db.scalar(
        select(Mission)
        .join(Parcel, Mission.parcel_id == Parcel.id)
        .join(Farm, Parcel.farm_id == Farm.id)
        .where(Mission.id == mission_id, Farm.org_id == org_id)
    )
    if mission is None:
        raise NotFoundError("Mission not found")
    return mission


async def _get_run(db: AsyncSession, run_id: UUID, org_id: UUID) -> MissionRun:
    run = await db.scalar(
        select(MissionRun)
        .join(Mission, MissionRun.mission_id == Mission.id)
        .join(Parcel, Mission.parcel_id == Parcel.id)
        .join(Farm, Parcel.farm_id == Farm.id)
        .where(MissionRun.id == run_id, Farm.org_id == org_id)
    )
    if run is None:
        raise NotFoundError("Mission run not found")
    return run


def _build_plan(payload: MissionPlanRequest, parcel: Parcel) -> MissionPlan:
    name = payload.name or f"{parcel.name} — {round(payload.altitude_m)} m"
    params = payload.model_dump(exclude={"parcel_id", "name"})
    try:
        return plan_grid(parcel.geom, params, parcel_id=str(parcel.id), name=name)
    except ValueError as exc:
        raise InvalidInputError(str(exc)) from exc


def _mission_out(row: Mission) -> MissionOut:
    return MissionOut(
        id=row.id,
        parcel_id=row.parcel_id,
        name=row.name,
        status=row.status,
        altitude_m=row.altitude_m,
        speed_ms=row.speed_ms,
        gimbal_pitch_deg=row.gimbal_pitch_deg,
        capture_mode=row.capture_mode,
        estimates=MissionEstimatesOut.model_validate(row.estimates),
        gsd_cm=row.gsd_cm,
        sha256=row.sha256,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _mission_detail(row: Mission) -> MissionDetailOut:
    base = _mission_out(row).model_dump()
    return MissionDetailOut(
        **base,
        format_version=int(row.plan["format_version"]),
        photo_points=[MissionPhotoPointOut.model_validate(item) for item in row.plan["photo_points"]],
        legs=[MissionLegOut.model_validate(item) for item in row.plan["legs"]],
        battery_splits=[MissionBatterySplitOut.model_validate(item) for item in row.plan["battery_splits"]],
        geofence=cast(dict[str, Any], row.plan["geofence"]),
        limits=cast(dict[str, Any], row.plan["limits"]),
        lines=[MissionLineOut.model_validate(item) for item in row.lines],
        params=dict(row.params),
        path_length_m=row.path_length_m,
    )


async def _run_out(db: AsyncSession, run: MissionRun) -> MissionRunOut:
    events_count = int(
        await db.scalar(
            select(func.count()).select_from(MissionRunEvent).where(MissionRunEvent.run_id == run.id)
        )
        or 0
    )
    photos_taken = int(
        await db.scalar(
            select(func.count())
            .select_from(MissionRunEvent)
            .where(
                MissionRunEvent.run_id == run.id,
                MissionRunEvent.event_type == "photo_taken",
            )
        )
        or 0
    )
    return MissionRunOut(
        id=run.id,
        mission_id=run.mission_id,
        flight_id=run.flight_id,
        pilot=run.pilot,
        status=run.status,
        started_at=run.started_at,
        ended_at=run.ended_at,
        last_point_index=run.last_point_index,
        photos_taken=photos_taken,
        events_count=events_count,
    )


@router.post("/plan", response_model=MissionPlanPreviewOut)
async def preview_mission(
    payload: MissionPlanRequest,
    db: DbDep,
    current_user: CurrentUserDep,
) -> MissionPlanPreviewOut:
    """Preview flight lines, photo points and estimates without saving."""
    parcel = await _get_parcel(db, payload.parcel_id, current_user.org_id)
    plan = _build_plan(payload, parcel)
    return MissionPlanPreviewOut.model_validate(plan.preview_dict())


@router.post("", response_model=MissionDetailOut, status_code=201)
async def create_mission(
    payload: MissionCreate,
    db: DbDep,
    current_user: CurrentUserDep,
) -> MissionDetailOut:
    """Plan and persist a mission in ``draft`` status."""
    parcel = await _get_parcel(db, payload.parcel_id, current_user.org_id)
    plan = _build_plan(payload, parcel)
    mission_id = uuid7()
    signed = plan.signed_payload(mission_id=str(mission_id), name=plan.name)
    row = Mission(
        id=mission_id,
        parcel_id=parcel.id,
        name=plan.name,
        status="draft",
        altitude_m=plan.altitude_m,
        speed_ms=plan.speed_ms,
        gimbal_pitch_deg=plan.gimbal_pitch_deg,
        capture_mode=plan.capture_mode,
        params=plan.params,
        plan=signed,
        lines=[line.to_dict() for line in plan.lines],
        sha256=signed["sha256"],
        estimates=plan.estimates,
        gsd_cm=plan.gsd_cm,
        path_length_m=plan.path_length_m,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _mission_detail(row)


@router.get("", response_model=Page[MissionOut])
async def list_missions(
    db: DbDep,
    current_user: CurrentUserDep,
    parcel_id: UUID | None = None,
    status: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[MissionOut]:
    conditions = [Farm.org_id == current_user.org_id]
    if parcel_id is not None:
        conditions.append(Mission.parcel_id == parcel_id)
    if status is not None:
        conditions.append(Mission.status == status)
    base = (
        select(Mission)
        .join(Parcel, Mission.parcel_id == Parcel.id)
        .join(Farm, Parcel.farm_id == Farm.id)
        .where(*conditions)
    )
    total = await db.scalar(
        select(func.count())
        .select_from(Mission)
        .join(Parcel, Mission.parcel_id == Parcel.id)
        .join(Farm, Parcel.farm_id == Farm.id)
        .where(*conditions)
    )
    rows = (await db.scalars(base.order_by(Mission.created_at.desc()).offset(offset).limit(limit))).all()
    return Page(items=[_mission_out(row) for row in rows], total=int(total or 0))


@router.get("/{mission_id}", response_model=DroneAppMissionOut | MissionDetailOut)
async def get_mission(
    mission_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
    format: Literal["json"] | None = None,
) -> DroneAppMissionOut | MissionDetailOut:
    """Return mission detail, or the exact DroneApp JSON with ``?format=json``."""
    row = await _get_mission(db, mission_id, current_user.org_id)
    if format == "json":
        return DroneAppMissionOut.model_validate(row.plan)
    return _mission_detail(row)


@router.patch("/{mission_id}", response_model=MissionDetailOut)
async def update_mission(
    mission_id: UUID,
    payload: MissionUpdate,
    db: DbDep,
    current_user: CurrentUserDep,
) -> MissionDetailOut:
    """Rename a mission or mark it ready for DroneApp (draft -> ready)."""
    row = await _get_mission(db, mission_id, current_user.org_id)
    if payload.name is not None:
        row.name = payload.name
    if payload.status is not None and payload.status != row.status:
        if row.status in {"flown", "partially_flown"}:
            raise ConflictError("A flown mission cannot change status")
        if {row.status, payload.status} - {"draft", "ready"}:
            raise ConflictError(f"Invalid mission status transition: {row.status} -> {payload.status}")
        row.status = payload.status
    if payload.name is not None:
        row.plan = {**row.plan, "name": row.name}
        # Recompute hash after renaming so DroneApp still validates it.
        from agridrone.mission.types import compute_mission_sha256

        row.sha256 = compute_mission_sha256(row.plan)
        row.plan = {**row.plan, "sha256": row.sha256}
    await db.commit()
    await db.refresh(row)
    return _mission_detail(row)


@router.delete("/{mission_id}", status_code=204)
async def delete_mission(
    mission_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
) -> Response:
    row = await _get_mission(db, mission_id, current_user.org_id)
    await db.delete(row)
    await db.commit()
    return Response(status_code=204)


@router.get("/{mission_id}/export")
async def export_mission_endpoint(
    mission_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
    format: Literal["json", "kml", "litchi_csv"] = "json",
) -> Response:
    """Download a mission as internal JSON, KML or Litchi CSV."""
    row = await _get_mission(db, mission_id, current_user.org_id)
    content, media_type, extension = export_mission(row.plan, format, lines=row.lines)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="mission-{mission_id}.{extension}"'},
    )


@router.post("/{mission_id}/runs", response_model=MissionRunStartedOut, status_code=201)
async def start_mission_run(
    mission_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
    payload: MissionRunCreate | None = None,
) -> MissionRunStartedOut:
    """Start a DroneApp flight run and create/link its DroneAPI flight."""
    mission = await _get_mission(db, mission_id, current_user.org_id)
    previous = await db.scalar(
        select(MissionRun)
        .where(MissionRun.mission_id == mission.id)
        .order_by(MissionRun.started_at.desc())
        .limit(1)
    )
    resume_from = None
    if previous is not None and previous.status == "partial" and previous.last_point_index is not None:
        resume_from = previous.last_point_index + 1
    now = datetime.now(UTC)
    flight = Flight(
        parcel_id=mission.parcel_id,
        flown_at=now,
        type="routine",
        altitude_m=mission.altitude_m,
        status="planned",
        notes=f"mission_id={mission.id}",
    )
    db.add(flight)
    await db.flush()
    run = MissionRun(
        mission_id=mission.id,
        flight_id=flight.id,
        pilot=(payload.pilot if payload and payload.pilot else current_user.email),
        status="in_progress",
        started_at=now,
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)
    return MissionRunStartedOut(
        run_id=run.id,
        mission_id=mission.id,
        flight_id=cast(UUID, run.flight_id),
        resume_from_index=resume_from,
    )


@router.get("/{mission_id}/runs", response_model=Page[MissionRunOut])
async def list_mission_runs(
    mission_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[MissionRunOut]:
    """List flight runs and progress for a mission (web detail view)."""
    mission = await _get_mission(db, mission_id, current_user.org_id)
    total = await db.scalar(
        select(func.count()).select_from(MissionRun).where(MissionRun.mission_id == mission.id)
    )
    rows = (
        await db.scalars(
            select(MissionRun)
            .where(MissionRun.mission_id == mission.id)
            .order_by(MissionRun.started_at.desc())
            .offset(offset)
            .limit(limit)
        )
    ).all()
    return Page(items=[await _run_out(db, run) for run in rows], total=int(total or 0))


@runs_router.get("/{run_id}", response_model=MissionRunOut)
async def get_mission_run(
    run_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
) -> MissionRunOut:
    run = await _get_run(db, run_id, current_user.org_id)
    return await _run_out(db, run)


@runs_router.post("/{run_id}/events", response_model=RunEventsOut)
async def post_run_events(
    run_id: UUID,
    payload: RunEventsIn | list[RunEventIn],
    db: DbDep,
    current_user: CurrentUserDep,
) -> RunEventsOut:
    """Append a batch of DroneApp outbox events idempotently by ``event_id``."""
    run = await _get_run(db, run_id, current_user.org_id)
    events = payload.events if isinstance(payload, RunEventsIn) else payload
    if not events:
        return RunEventsOut(accepted=0, duplicates=0, total=0)
    event_ids = [event.event_id for event in events]
    existing = set(
        await db.scalars(select(MissionRunEvent.event_id).where(MissionRunEvent.event_id.in_(set(event_ids))))
    )
    seen: set[UUID] = set()
    accepted = 0
    duplicates = 0
    for event in events:
        if event.event_id in existing or event.event_id in seen:
            duplicates += 1
            continue
        seen.add(event.event_id)
        dumped = event.model_dump(mode="json", by_alias=False, exclude_none=True)
        row = MissionRunEvent(
            run_id=run.id,
            event_id=event.event_id,
            event_type=event.event_type,
            point_index=event.point_index,
            event_time=event.timestamp,
            payload=dumped,
        )
        db.add(row)
        accepted += 1
        if event.event_type == "run_started" and run.flight_id is None:
            mission_for_event = await db.get(Mission, run.mission_id)
            if mission_for_event is None:
                raise NotFoundError("Mission not found")
            flight = Flight(
                parcel_id=mission_for_event.parcel_id,
                flown_at=event.timestamp or datetime.now(UTC),
                type="routine",
                altitude_m=mission_for_event.altitude_m,
                status="planned",
                notes=f"mission_run_id={run.id}",
            )
            db.add(flight)
            await db.flush()
            run.flight_id = flight.id
        if (
            event.event_type == "photo_taken"
            and event.point_index is not None
            and (run.last_point_index is None or event.point_index > run.last_point_index)
        ):
            run.last_point_index = event.point_index
    await db.commit()
    return RunEventsOut(accepted=accepted, duplicates=duplicates, total=len(events))


@runs_router.patch("/{run_id}", response_model=MissionRunOut)
async def patch_mission_run(
    run_id: UUID,
    payload: MissionRunUpdate,
    db: DbDep,
    current_user: CurrentUserDep,
) -> MissionRunOut:
    """Finish a run as completed/aborted/partial and update mission status."""
    run = await _get_run(db, run_id, current_user.org_id)
    mission = await db.get(Mission, run.mission_id)
    if mission is None:
        raise NotFoundError("Mission not found")
    total_points = len(mission.plan.get("photo_points", []))
    if payload.last_point_index is not None:
        run.last_point_index = payload.last_point_index
    elif payload.status == "completed" and total_points:
        run.last_point_index = total_points - 1
    run.status = payload.status
    run.ended_at = datetime.now(UTC)
    if payload.status == "completed":
        mission.status = "flown"
    elif payload.status == "partial":
        mission.status = "partially_flown"
    else:
        if run.last_point_index is not None and run.last_point_index < max(total_points - 1, 0):
            mission.status = "partially_flown"
        else:
            mission.status = "ready"
    if run.flight_id is not None:
        flight = await db.get(Flight, run.flight_id)
        if flight is not None:
            flight.status = {"completed": "flown", "partial": "partially_flown", "aborted": "aborted"}[
                payload.status
            ]
    await db.commit()
    await db.refresh(run)
    return await _run_out(db, run)
