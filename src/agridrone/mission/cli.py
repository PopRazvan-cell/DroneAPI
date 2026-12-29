"""CLI commands for the pure mission planner (step 14)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

import typer

from agridrone.core.errors import AgriDroneError
from agridrone.core.ids import uuid7

mission_app = typer.Typer(
    help="Plan and export missions (step 14).",
    no_args_is_help=True,
)


def _parcel_geometry_from_file(path: Path) -> dict[str, Any]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if payload.get("type") == "FeatureCollection":
        features = payload.get("features") or []
        if not features:
            raise ValueError("Parcel GeoJSON has no features")
        payload = features[0]["geometry"]
    elif payload.get("type") == "Feature":
        payload = payload["geometry"]
    if not isinstance(payload, dict):
        raise ValueError("Parcel GeoJSON does not contain a geometry object")
    return payload


@mission_app.command("plan")
def plan_command(
    parcel: Annotated[Path, typer.Option("--parcel", exists=True, help="Parcel GeoJSON (WGS84).")],
    out: Annotated[Path, typer.Option("--out", help="Output mission/export file.")],
    format: Annotated[str, typer.Option("--format", help="json, kml or litchi_csv.")] = "json",
    name: Annotated[str | None, typer.Option("--name", help="Mission name.")] = None,
    altitude_m: Annotated[float, typer.Option("--altitude", help="Altitude above takeoff, metres.")] = 80.0,
    front_overlap: Annotated[float, typer.Option("--front-overlap", help="Forward overlap, 0..1.")] = 0.70,
    side_overlap: Annotated[float, typer.Option("--side-overlap", help="Side overlap, 0..1.")] = 0.75,
    max_speed_ms: Annotated[float, typer.Option("--max-speed", help="Maximum speed m/s.")] = 6.0,
    line_angle_deg: Annotated[
        float | None, typer.Option("--angle", help="Line angle in degrees CCW from east (auto if omitted).")
    ] = None,
    buffer_m: Annotated[float, typer.Option("--buffer", help="Buffer around parcel, metres.")] = 5.0,
    gimbal_pitch_deg: Annotated[float, typer.Option("--gimbal-pitch", help="Gimbal pitch, degrees.")] = -90.0,
    capture_mode: Annotated[str, typer.Option("--capture-mode", help="hover or fly_through.")] = "hover",
    usable_flight_min: Annotated[
        float, typer.Option("--usable-flight-min", help="Usable minutes/battery.")
    ] = 18.0,
) -> None:
    """Plan a grid mission from a parcel GeoJSON and write JSON/KML/Litchi CSV."""
    from agridrone.mission.export import export_mission
    from agridrone.mission.grid import plan_grid

    try:
        parcel_geom = _parcel_geometry_from_file(Path(parcel))
        plan = plan_grid(
            parcel_geom,
            {
                "altitude_m": altitude_m,
                "front_overlap": front_overlap,
                "side_overlap": side_overlap,
                "max_speed_ms": max_speed_ms,
                "line_angle_deg": line_angle_deg,
                "buffer_m": buffer_m,
                "gimbal_pitch_deg": gimbal_pitch_deg,
                "capture_mode": capture_mode,
                "usable_flight_min": usable_flight_min,
            },
            name=name or f"{Path(parcel).stem} — {round(altitude_m)} m",
        )
        payload = plan.signed_payload(mission_id=str(uuid7()), name=plan.name)
        content, _, _ = export_mission(
            payload,
            format,
            lines=[line.to_dict() for line in plan.lines],
        )
    except (ValueError, AgriDroneError) as exc:
        typer.echo(f"Mission planning failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    out_path = Path(out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(content, encoding="utf-8")
    typer.echo(
        f"Wrote {out_path} · photos={plan.photo_count} · duration={plan.estimates['duration_min']} min · "
        f"batteries={plan.estimates['batteries']} · GSD={plan.gsd_cm:.2f} cm"
    )
