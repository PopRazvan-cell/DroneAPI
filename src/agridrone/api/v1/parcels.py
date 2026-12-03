"""Parcel CRUD, crops and import endpoints."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, Query, Response, UploadFile
from sqlalchemy import func, select

from agridrone.api.deps import CurrentUserDep, DbDep
from agridrone.api.v1.schemas import (
    CropCreate,
    CropOut,
    ImportItem,
    ImportResult,
    Page,
    ParcelCreate,
    ParcelOut,
    ParcelUpdate,
)
from agridrone.core.errors import ConflictError, InvalidInputError, NotFoundError
from agridrone.db.models import Farm, Parcel, SeasonCrop
from agridrone.geo.importers import read_import_file
from agridrone.geo.parcels import (
    geometry_to_geojson,
    normalize_parcel_geometry,
    parse_bbox_query,
)

router = APIRouter(prefix="/parcels", tags=["parcels"])
_MAX_IMPORT_BYTES = 50 * 1024 * 1024


async def _get_farm(db: DbDep, farm_id: UUID, org_id: UUID) -> Farm:
    farm = await db.scalar(select(Farm).where(Farm.id == farm_id, Farm.org_id == org_id))
    if farm is None:
        raise NotFoundError("Farm not found")
    return farm


async def _get_parcel(db: DbDep, parcel_id: UUID, org_id: UUID) -> Parcel:
    parcel = await db.scalar(
        select(Parcel)
        .join(Farm, Parcel.farm_id == Farm.id)
        .where(Parcel.id == parcel_id, Farm.org_id == org_id)
    )
    if parcel is None:
        raise NotFoundError("Parcel not found")
    return parcel


def _parcel_values(
    geometry_payload: dict[str, object],
) -> tuple[dict[str, object], float, float, float, float, float]:
    normalized = normalize_parcel_geometry(geometry_payload)
    min_lon, min_lat, max_lon, max_lat = normalized.bbox
    return (
        geometry_to_geojson(normalized.geometry),
        normalized.area_ha,
        min_lon,
        min_lat,
        max_lon,
        max_lat,
    )


@router.get("", response_model=Page[ParcelOut])
async def list_parcels(
    db: DbDep,
    current_user: CurrentUserDep,
    farm_id: UUID | None = None,
    bbox: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[ParcelOut]:
    conditions = [Farm.org_id == current_user.org_id]
    if farm_id is not None:
        conditions.append(Parcel.farm_id == farm_id)
    if bbox is not None:
        min_lon, min_lat, max_lon, max_lat = parse_bbox_query(bbox)
        conditions.extend(
            [
                Parcel.bbox_max_lon >= min_lon,
                Parcel.bbox_min_lon <= max_lon,
                Parcel.bbox_max_lat >= min_lat,
                Parcel.bbox_min_lat <= max_lat,
            ]
        )
    total = await db.scalar(
        select(func.count()).select_from(Parcel).join(Farm, Parcel.farm_id == Farm.id).where(*conditions)
    )
    rows = (
        await db.scalars(
            select(Parcel)
            .join(Farm, Parcel.farm_id == Farm.id)
            .where(*conditions)
            .order_by(Parcel.name)
            .offset(offset)
            .limit(limit)
        )
    ).all()
    return Page(items=[ParcelOut.model_validate(row) for row in rows], total=int(total or 0))


@router.post("", response_model=ParcelOut, status_code=201)
async def create_parcel(
    payload: ParcelCreate,
    db: DbDep,
    current_user: CurrentUserDep,
) -> ParcelOut:
    await _get_farm(db, payload.farm_id, current_user.org_id)
    (
        geometry,
        area_ha,
        min_lon,
        min_lat,
        max_lon,
        max_lat,
    ) = _parcel_values(payload.geom.model_dump())
    parcel = Parcel(
        farm_id=payload.farm_id,
        name=payload.name,
        geom=geometry,
        bbox_min_lon=min_lon,
        bbox_min_lat=min_lat,
        bbox_max_lon=max_lon,
        bbox_max_lat=max_lat,
        area_ha=area_ha,
        apia_code=payload.apia_code,
        notes=payload.notes,
    )
    db.add(parcel)
    await db.commit()
    await db.refresh(parcel)
    return ParcelOut.model_validate(parcel)


@router.post("/import", response_model=ImportResult)
async def import_parcels(
    db: DbDep,
    current_user: CurrentUserDep,
    farm_id: Annotated[UUID, Form()],
    file: Annotated[UploadFile, File()],
    commit: Annotated[bool, Form()] = False,
) -> ImportResult:
    await _get_farm(db, farm_id, current_user.org_id)
    content = await file.read()
    if len(content) > _MAX_IMPORT_BYTES:
        raise InvalidInputError("Import file is larger than 50 MB")
    imported = read_import_file(file.filename or "", content)
    prepared: list[tuple[str, dict[str, object], float, float, float, float, float]] = []
    for item in imported:
        geometry, area_ha, min_lon, min_lat, max_lon, max_lat = _parcel_values(
            geometry_to_geojson(item.geometry)
        )
        prepared.append((item.name, geometry, area_ha, min_lon, min_lat, max_lon, max_lat))

    committed = 0
    if commit:
        for name, geometry, area_ha, min_lon, min_lat, max_lon, max_lat in prepared:
            db.add(
                Parcel(
                    farm_id=farm_id,
                    name=name,
                    geom=geometry,
                    bbox_min_lon=min_lon,
                    bbox_min_lat=min_lat,
                    bbox_max_lon=max_lon,
                    bbox_max_lat=max_lat,
                    area_ha=area_ha,
                )
            )
            committed += 1
        await db.commit()

    items = [
        ImportItem(name=name, area_ha=round(area_ha, 4), geom=geometry)  # type: ignore[arg-type]
        for name, geometry, area_ha, *_ in prepared
    ]
    return ImportResult(items=items, total=len(items), committed=committed)


@router.get("/{parcel_id}", response_model=ParcelOut)
async def get_parcel(
    parcel_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
) -> ParcelOut:
    parcel = await _get_parcel(db, parcel_id, current_user.org_id)
    return ParcelOut.model_validate(parcel)


@router.patch("/{parcel_id}", response_model=ParcelOut)
async def update_parcel(
    parcel_id: UUID,
    payload: ParcelUpdate,
    db: DbDep,
    current_user: CurrentUserDep,
) -> ParcelOut:
    parcel = await _get_parcel(db, parcel_id, current_user.org_id)
    changes = payload.model_dump(exclude_unset=True)
    if "geom" in changes and changes["geom"] is not None:
        geometry, area_ha, min_lon, min_lat, max_lon, max_lat = _parcel_values(changes["geom"])
        parcel.geom = geometry
        parcel.area_ha = area_ha
        parcel.bbox_min_lon = min_lon
        parcel.bbox_min_lat = min_lat
        parcel.bbox_max_lon = max_lon
        parcel.bbox_max_lat = max_lat
    if "name" in changes and changes["name"] is not None:
        parcel.name = changes["name"]
    if "apia_code" in changes:
        parcel.apia_code = changes["apia_code"]
    if "notes" in changes:
        parcel.notes = changes["notes"]
    await db.commit()
    await db.refresh(parcel)
    return ParcelOut.model_validate(parcel)


@router.delete("/{parcel_id}", status_code=204)
async def delete_parcel(
    parcel_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
) -> Response:
    parcel = await _get_parcel(db, parcel_id, current_user.org_id)
    await db.delete(parcel)
    await db.commit()
    return Response(status_code=204)


@router.get("/{parcel_id}/crops", response_model=list[CropOut])
async def list_crops(
    parcel_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
) -> list[CropOut]:
    await _get_parcel(db, parcel_id, current_user.org_id)
    rows = (
        await db.scalars(
            select(SeasonCrop).where(SeasonCrop.parcel_id == parcel_id).order_by(SeasonCrop.season.desc())
        )
    ).all()
    return [CropOut.model_validate(row) for row in rows]


@router.post("/{parcel_id}/crops", response_model=CropOut, status_code=201)
async def create_crop(
    parcel_id: UUID,
    payload: CropCreate,
    db: DbDep,
    current_user: CurrentUserDep,
) -> CropOut:
    await _get_parcel(db, parcel_id, current_user.org_id)
    existing = await db.scalar(
        select(SeasonCrop).where(SeasonCrop.parcel_id == parcel_id, SeasonCrop.season == payload.season)
    )
    if existing is not None:
        raise ConflictError("A crop already exists for this parcel and season")
    crop = SeasonCrop(parcel_id=parcel_id, **payload.model_dump())
    db.add(crop)
    await db.commit()
    await db.refresh(crop)
    return CropOut.model_validate(crop)
