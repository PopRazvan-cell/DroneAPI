"""Seed fixture builder for the demo organization, farm and parcels."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agridrone.core.ids import uuid7

DEFAULT_SCENES = ("water_s42", "gaps_rows_s7", "gaps_dense_s3")
CENTER_LON = 27.10
CENTER_LAT = 44.55
SEASON = 2026

_CROP_BY_PRESET: dict[str, tuple[str, float | None, float | None]] = {
    "water": ("sunflower", 55_000.0, 0.70),
    "gaps_rows": ("corn", 75_000.0, 0.70),
    "gaps_dense": ("wheat", 4_500_000.0, None),
    "tiny": ("corn", 75_000.0, 0.70),
}


def scene_dirs(scenes_dir: Path, names: Sequence[str] = DEFAULT_SCENES) -> list[Path]:
    base = Path(scenes_dir)
    paths = [base / name for name in names]
    missing = [path for path in paths if not (path / "parcel.geojson").is_file()]
    if missing:
        joined = ", ".join(str(path) for path in missing)
        raise FileNotFoundError(f"Missing generated scenes: {joined}. Run `agridrone mock generate` first.")
    return paths


def _read_scene(scene_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    scene = json.loads((scene_dir / "scene.json").read_text(encoding="utf-8"))
    parcel = json.loads((scene_dir / "parcel.geojson").read_text(encoding="utf-8"))
    feature = parcel["features"][0]
    return scene, feature


def build_seed_plan(scene_paths: Sequence[Path]) -> dict[str, Any]:
    """Build a deterministic-shaped seed document from generated scenes."""
    if not scene_paths:
        raise ValueError("At least one scene is required")

    organization_id = uuid7()
    farm_id = uuid7()
    farms = []
    parcels: list[dict[str, Any]] = []
    crops: list[dict[str, Any]] = []
    scene_by_parcel: dict[str, Path] = {}

    for index, scene_dir in enumerate(scene_paths, start=1):
        scene_dir = Path(scene_dir)
        scene, feature = _read_scene(scene_dir)
        parcel_id = uuid7()
        preset = str(scene["preset"])
        crop_name, density, row_spacing = _CROP_BY_PRESET.get(preset, ("unknown", None, None))
        area_m2 = float(scene["metrics"]["parcel_area_m2"])
        scene_by_parcel[str(parcel_id)] = scene_dir
        parcels.append(
            {
                "id": str(parcel_id),
                "farm_id": str(farm_id),
                "name": f"Parcela {preset} {index}",
                "geom": feature["geometry"],
                "bbox_wgs84": scene["bbox_wgs84"],
                "area_ha": round(area_m2 / 10_000.0, 4),
                "apia_code": f"AG-{index:03d}",
                "notes": f"Seed din scena sintetică {scene_dir.name}.",
                "scene_dir": str(scene_dir),
                "preset": preset,
            }
        )
        crops.append(
            {
                "id": str(uuid7()),
                "parcel_id": str(parcel_id),
                "season": SEASON,
                "crop": crop_name,
                "sowing_date": f"{SEASON}-04-15",
                "target_density_per_ha": density,
                "row_spacing_m": row_spacing,
            }
        )

    farms.append(
        {
            "id": str(farm_id),
            "org_id": str(organization_id),
            "name": "Ferma Bărăgan (demo)",
            "location": {"type": "Point", "coordinates": [CENTER_LON, CENTER_LAT]},
            "notes": "Fermă demo construită din scenele sintetice din pasul 02.",
        }
    )

    water_parcel = next((parcel for parcel in parcels if parcel["preset"] == "water"), parcels[0])
    water_scene = scene_by_parcel[water_parcel["id"]]
    flights: list[dict[str, Any]] = []
    for flight_type, flown_at in (
        ("reference_dry", "2026-05-10T08:00:00+00:00"),
        ("post_rain", "2026-05-18T09:00:00+00:00"),
        ("post_rain", "2026-05-23T09:00:00+00:00"),
    ):
        flights.append(
            {
                "id": str(uuid7()),
                "parcel_id": water_parcel["id"],
                "flown_at": flown_at,
                "type": flight_type,
                "altitude_m": 80.0,
                "status": "succeeded",
                "notes": "Zbor istoric din seed; procesarea completă vine în pașii 04–11.",
                "scene_dir": str(water_scene),
            }
        )

    return {
        "version": 1,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "season": SEASON,
        "organization": {
            "id": str(organization_id),
            "name": "AgriDrone Demo",
            "slug": "agridrone-demo",
        },
        "farms": farms,
        "parcels": parcels,
        "crops": crops,
        "flights": flights,
    }


def write_seed_plan(plan: dict[str, Any], path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
