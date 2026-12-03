"""Seed fixture tests."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

from typer.testing import CliRunner

from agridrone.cli import app
from agridrone.mock.seed import build_seed_plan, scene_dirs

runner = CliRunner()

_PARCEL = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {"name": "demo"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [
                        [27.099, 44.549],
                        [27.101, 44.549],
                        [27.101, 44.551],
                        [27.099, 44.551],
                        [27.099, 44.549],
                    ]
                ],
            },
        }
    ],
}


def _make_scene(root: Path, name: str, preset: str) -> Path:
    directory = root / name
    directory.mkdir(parents=True)
    (directory / "parcel.geojson").write_text(json.dumps(_PARCEL), encoding="utf-8")
    (directory / "scene.json").write_text(
        json.dumps(
            {
                "preset": preset,
                "metrics": {"parcel_area_m2": 40000.0},
                "bbox_wgs84": [27.099, 44.549, 27.101, 44.551],
            }
        ),
        encoding="utf-8",
    )
    return directory


def test_build_seed_plan(tmp_path: Path) -> None:
    paths = [
        _make_scene(tmp_path, "water_s42", "water"),
        _make_scene(tmp_path, "gaps_rows_s7", "gaps_rows"),
        _make_scene(tmp_path, "gaps_dense_s3", "gaps_dense"),
    ]
    plan = build_seed_plan(paths)

    assert plan["organization"]["slug"] == "agridrone-demo"
    assert len(plan["farms"]) == 1
    assert len(plan["parcels"]) == 3
    assert len(plan["crops"]) == 3
    assert len(plan["flights"]) == 3
    assert all(parcel["area_ha"] > 0 for parcel in plan["parcels"])

    water_parcel = next(parcel for parcel in plan["parcels"] if parcel["preset"] == "water")
    assert all(flight["parcel_id"] == water_parcel["id"] for flight in plan["flights"])
    assert [flight["type"] for flight in plan["flights"]] == [
        "reference_dry",
        "post_rain",
        "post_rain",
    ]

    for key in ("organization", "farms", "parcels", "crops", "flights"):
        collection = plan[key] if isinstance(plan[key], list) else [plan[key]]
        for item in collection:
            assert UUID(item["id"]).version == 7


def test_scene_dirs_requires_generated_scenes(tmp_path: Path) -> None:
    try:
        scene_dirs(tmp_path)
    except FileNotFoundError as exc:
        assert "mock generate" in str(exc)
    else:
        raise AssertionError("missing scenes should fail")


def test_seed_db_cli_writes_fixture(tmp_path: Path) -> None:
    scenes = tmp_path / "synthetic"
    _make_scene(scenes, "water_s42", "water")
    _make_scene(scenes, "gaps_rows_s7", "gaps_rows")
    _make_scene(scenes, "gaps_dense_s3", "gaps_dense")
    out = tmp_path / "seed.json"
    result = runner.invoke(
        app,
        ["mock", "seed-db", "--scenes-dir", str(scenes), "--out", str(out)],
    )

    assert result.exit_code == 0, result.output
    plan = json.loads(out.read_text(encoding="utf-8"))
    assert len(plan["parcels"]) == 3
    assert "step 03" in result.output
