"""Preset definitions for deterministic synthetic scenes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

PresetName = Literal["water", "gaps_rows", "gaps_dense", "tiny"]
SceneKind = Literal["water", "gaps_rows", "gaps_dense", "mixed"]


@dataclass(frozen=True, slots=True)
class Preset:
    name: PresetName
    width_m: float
    height_m: float
    gsd_m: float
    kind: SceneKind
    parcel_buffer_m: float
    row_spacing_m: float | None = None
    plant_spacing_m: float | None = None

    @property
    def width_px(self) -> int:
        return round(self.width_m / self.gsd_m)

    @property
    def height_px(self) -> int:
        return round(self.height_m / self.gsd_m)


PRESETS: dict[PresetName, Preset] = {
    "water": Preset(
        name="water",
        width_m=300.0,
        height_m=200.0,
        gsd_m=0.05,
        kind="water",
        parcel_buffer_m=10.0,
    ),
    "gaps_rows": Preset(
        name="gaps_rows",
        width_m=120.0,
        height_m=80.0,
        gsd_m=0.02,
        kind="gaps_rows",
        parcel_buffer_m=10.0,
        row_spacing_m=0.70,
        plant_spacing_m=0.20,
    ),
    "gaps_dense": Preset(
        name="gaps_dense",
        width_m=150.0,
        height_m=100.0,
        gsd_m=0.03,
        kind="gaps_dense",
        parcel_buffer_m=10.0,
    ),
    "tiny": Preset(
        name="tiny",
        width_m=25.6,
        height_m=25.6,
        gsd_m=0.05,
        kind="mixed",
        parcel_buffer_m=1.5,
        row_spacing_m=0.70,
        plant_spacing_m=0.20,
    ),
}

PRESET_NAMES: tuple[PresetName, ...] = tuple(PRESETS)


def get_preset(name: str) -> Preset:
    """Return a preset by name or raise a ``KeyError`` with a useful message."""
    try:
        return PRESETS[name]  # type: ignore[index]
    except KeyError as exc:
        available = ", ".join(PRESET_NAMES)
        raise KeyError(f"Unknown preset {name!r}; choose one of: {available}") from exc
