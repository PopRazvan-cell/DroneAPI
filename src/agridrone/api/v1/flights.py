"""Flight endpoints (organization-scoped)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from agridrone.api.deps import CurrentUserDep, DbDep
from agridrone.api.v1.schemas import FlightCreate, FlightOut, Page
from agridrone.core.errors import NotFoundError
from agridrone.db.models import Farm, Flight, Parcel

router = APIRouter(prefix="/flights", tags=["flights"])


async def _get_parcel(db: DbDep, parcel_id: UUID, org_id: UUID) -> Parcel:
    parcel = await db.scalar(
        select(Parcel)
        .join(Farm, Parcel.farm_id == Farm.id)
        .where(Parcel.id == parcel_id, Farm.org_id == org_id)
    )
    if parcel is None:
        raise NotFoundError("Parcel not found")
    return parcel


async def _get_flight(db: DbDep, flight_id: UUID, org_id: UUID) -> Flight:
    flight = await db.scalar(
        select(Flight)
        .join(Parcel, Flight.parcel_id == Parcel.id)
        .join(Farm, Parcel.farm_id == Farm.id)
        .where(Flight.id == flight_id, Farm.org_id == org_id)
    )
    if flight is None:
        raise NotFoundError("Flight not found")
    return flight


@router.get("", response_model=Page[FlightOut])
async def list_flights(
    db: DbDep,
    current_user: CurrentUserDep,
    parcel_id: UUID | None = None,
    from_date: Annotated[datetime | None, Query(alias="from")] = None,
    to_date: Annotated[datetime | None, Query(alias="to")] = None,
    flight_type: Annotated[str | None, Query(alias="type")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[FlightOut]:
    conditions = [Farm.org_id == current_user.org_id]
    if parcel_id is not None:
        conditions.append(Flight.parcel_id == parcel_id)
    if from_date is not None:
        conditions.append(Flight.flown_at >= from_date)
    if to_date is not None:
        conditions.append(Flight.flown_at <= to_date)
    if flight_type is not None:
        conditions.append(Flight.type == flight_type)
    base = (
        select(Flight)
        .join(Parcel, Flight.parcel_id == Parcel.id)
        .join(Farm, Parcel.farm_id == Farm.id)
        .where(*conditions)
    )
    count_query = (
        select(func.count())
        .select_from(Flight)
        .join(Parcel, Flight.parcel_id == Parcel.id)
        .join(Farm, Parcel.farm_id == Farm.id)
        .where(*conditions)
    )
    total = await db.scalar(count_query)
    rows = (await db.scalars(base.order_by(Flight.flown_at.desc()).offset(offset).limit(limit))).all()
    return Page(items=[FlightOut.model_validate(row) for row in rows], total=int(total or 0))


@router.post("", response_model=FlightOut, status_code=201)
async def create_flight(
    payload: FlightCreate,
    db: DbDep,
    current_user: CurrentUserDep,
) -> FlightOut:
    await _get_parcel(db, payload.parcel_id, current_user.org_id)
    flight = Flight(
        parcel_id=payload.parcel_id,
        flown_at=payload.flown_at,
        type=payload.type,
        altitude_m=payload.altitude_m,
        status=payload.status,
        notes=payload.notes,
    )
    db.add(flight)
    await db.commit()
    await db.refresh(flight)
    return FlightOut.model_validate(flight)


@router.get("/{flight_id}", response_model=FlightOut)
async def get_flight(
    flight_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
) -> FlightOut:
    flight = await _get_flight(db, flight_id, current_user.org_id)
    return FlightOut.model_validate(flight)
