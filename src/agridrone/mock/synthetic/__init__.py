"""Deterministic synthetic scene generator (step 02, Part A)."""

from agridrone.mock.synthetic.presets import PRESET_NAMES, PRESETS, Preset, get_preset
from agridrone.mock.synthetic.scene import SceneResult, generate_scene

__all__ = [
    "PRESETS",
    "PRESET_NAMES",
    "Preset",
    "SceneResult",
    "generate_scene",
    "get_preset",
]
