"""Aggregate router for ``/api/v1``."""

from __future__ import annotations

from fastapi import APIRouter

from agridrone.api.v1 import farms, flights, health, media, meta, missions, parcels, results

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(meta.router)
api_router.include_router(farms.router)
api_router.include_router(parcels.router)
api_router.include_router(flights.router)
api_router.include_router(media.router)
api_router.include_router(missions.router)
api_router.include_router(missions.runs_router)
api_router.include_router(results.router)
