"""Seed the demo organization, farm, parcels and flights from a fixture."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select

from agridrone.core.config import Settings
from agridrone.core.constants import DEV_ORG_SLUG, DEV_USER_EMAIL, DEV_USER_NAME
from agridrone.core.ids import uuid7
from agridrone.db.models import AppUser, Farm, Flight, Organization, Parcel, SeasonCrop
from agridrone.db.session import session_scope
from agridrone.geo.parcels import normalize_parcel_geometry


@dataclass(frozen=True, slots=True)
class SeedResult:
    organization_id: UUID
    parcels: int
    crops: int
    flights: int
    created: bool


async def seed_database(
    settings: Settings,
    seed_plan: dict[str, Any],
    *,
    force: bool = False,
) -> SeedResult:
    org_payload = seed_plan["organization"]
    org_id = UUID(org_payload["id"])
    async with session_scope(settings) as session:
        existing = await session.scalar(select(Organization).where(Organization.slug == DEV_ORG_SLUG))
        if existing is not None:
            if not force:
                return SeedResult(
                    organization_id=existing.id,
                    parcels=0,
                    crops=0,
                    flights=0,
                    created=False,
                )
            await session.execute(delete(Organization).where(Organization.slug == DEV_ORG_SLUG))
            await session.commit()

        session.add(Organization(id=org_id, name=org_payload["name"], slug=DEV_ORG_SLUG))
        await session.flush()
        session.add(
            AppUser(
                id=uuid7(),
                org_id=org_id,
                email=DEV_USER_EMAIL,
                name=DEV_USER_NAME,
                role="admin",
                is_active=True,
            )
        )

        farms = seed_plan.get("farms", [])
        if not farms:
            raise ValueError("Seed fixture has no farm")
        farm_payload = farms[0]
        coordinates = farm_payload["location"]["coordinates"]
        session.add(
            Farm(
                id=UUID(farm_payload["id"]),
                org_id=org_id,
                name=farm_payload["name"],
                location=farm_payload["location"],
                longitude=float(coordinates[0]),
                latitude=float(coordinates[1]),
                notes=farm_payload.get("notes"),
            )
        )
        await session.flush()

        for parcel_payload in seed_plan.get("parcels", []):
            normalized = normalize_parcel_geometry(parcel_payload["geom"])
            min_lon, min_lat, max_lon, max_lat = normalized.bbox
            session.add(
                Parcel(
                    id=UUID(parcel_payload["id"]),
                    farm_id=UUID(parcel_payload["farm_id"]),
                    name=parcel_payload["name"],
                    geom=parcel_payload["geom"],
                    bbox_min_lon=min_lon,
                    bbox_min_lat=min_lat,
                    bbox_max_lon=max_lon,
                    bbox_max_lat=max_lat,
                    area_ha=normalized.area_ha,
                    apia_code=parcel_payload.get("apia_code"),
                    notes=parcel_payload.get("notes"),
                )
            )

        await session.flush()

        for crop_payload in seed_plan.get("crops", []):
            sowing = crop_payload.get("sowing_date")
            session.add(
                SeasonCrop(
                    id=UUID(crop_payload["id"]),
                    parcel_id=UUID(crop_payload["parcel_id"]),
                    season=int(crop_payload["season"]),
                    crop=crop_payload["crop"],
                    sowing_date=date.fromisoformat(sowing) if sowing else None,
                    target_density_per_ha=crop_payload.get("target_density_per_ha"),
                    row_spacing_m=crop_payload.get("row_spacing_m"),
                )
            )

        for flight_payload in seed_plan.get("flights", []):
            notes = flight_payload.get("notes")
            scene_dir = flight_payload.get("scene_dir")
            if scene_dir:
                notes = f"{notes}; scene_dir={scene_dir}" if notes else f"scene_dir={scene_dir}"
            session.add(
                Flight(
                    id=UUID(flight_payload["id"]),
                    parcel_id=UUID(flight_payload["parcel_id"]),
                    flown_at=datetime.fromisoformat(flight_payload["flown_at"]),
                    type=flight_payload["type"],
                    altitude_m=float(flight_payload["altitude_m"]),
                    status=flight_payload.get("status", "planned"),
                    notes=notes,
                )
            )

        await session.commit()
        return SeedResult(
            organization_id=org_id,
            parcels=len(seed_plan.get("parcels", [])),
            crops=len(seed_plan.get("crops", [])),
            flights=len(seed_plan.get("flights", [])),
            created=True,
        )


def load_seed_plan(path: Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
