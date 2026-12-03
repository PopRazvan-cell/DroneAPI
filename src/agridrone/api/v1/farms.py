"""Farm CRUD endpoints (organization-scoped)."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response
from sqlalchemy import func, select

from agridrone.api.deps import CurrentUserDep, DbDep
from agridrone.api.v1.schemas import FarmCreate, FarmOut, FarmUpdate, Page
from agridrone.core.errors import NotFoundError
from agridrone.db.models import Farm
from agridrone.geo.parcels import valid_point

router = APIRouter(prefix="/farms", tags=["farms"])


async def _get_farm(db: DbDep, farm_id: UUID, org_id: UUID) -> Farm:
    farm = await db.scalar(select(Farm).where(Farm.id == farm_id, Farm.org_id == org_id))
    if farm is None:
        raise NotFoundError("Farm not found")
    return farm


@router.get("", response_model=Page[FarmOut])
async def list_farms(
    db: DbDep,
    current_user: CurrentUserDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[FarmOut]:
    condition = Farm.org_id == current_user.org_id
    total = await db.scalar(select(func.count()).select_from(Farm).where(condition))
    rows = (
        await db.scalars(select(Farm).where(condition).order_by(Farm.name).offset(offset).limit(limit))
    ).all()
    return Page(items=[FarmOut.model_validate(row) for row in rows], total=int(total or 0))


@router.post("", response_model=FarmOut, status_code=201)
async def create_farm(
    payload: FarmCreate,
    db: DbDep,
    current_user: CurrentUserDep,
) -> FarmOut:
    location = payload.location.model_dump()
    lon, lat = valid_point(location)
    farm = Farm(
        org_id=current_user.org_id,
        name=payload.name,
        location=location,
        longitude=lon,
        latitude=lat,
        notes=payload.notes,
    )
    db.add(farm)
    await db.commit()
    await db.refresh(farm)
    return FarmOut.model_validate(farm)


@router.get("/{farm_id}", response_model=FarmOut)
async def get_farm(
    farm_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
) -> FarmOut:
    farm = await _get_farm(db, farm_id, current_user.org_id)
    return FarmOut.model_validate(farm)


@router.patch("/{farm_id}", response_model=FarmOut)
async def update_farm(
    farm_id: UUID,
    payload: FarmUpdate,
    db: DbDep,
    current_user: CurrentUserDep,
) -> FarmOut:
    farm = await _get_farm(db, farm_id, current_user.org_id)
    changes = payload.model_dump(exclude_unset=True)
    if "location" in changes and changes["location"] is not None:
        location = changes["location"]
        lon, lat = valid_point(location)
        farm.location = location
        farm.longitude = lon
        farm.latitude = lat
    if "name" in changes and changes["name"] is not None:
        farm.name = changes["name"]
    if "notes" in changes:
        farm.notes = changes["notes"]
    await db.commit()
    await db.refresh(farm)
    return FarmOut.model_validate(farm)


@router.delete("/{farm_id}", status_code=204)
async def delete_farm(
    farm_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
) -> Response:
    farm = await _get_farm(db, farm_id, current_user.org_id)
    await db.delete(farm)
    await db.commit()
    return Response(status_code=204)
