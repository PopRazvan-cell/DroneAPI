"""Preset metadata tests."""

from __future__ import annotations

from agridrone.mock.synthetic.presets import PRESET_NAMES, PRESETS, get_preset


def test_all_presets_are_available() -> None:
    assert PRESET_NAMES == ("water", "gaps_rows", "gaps_dense", "tiny")
    for name in PRESET_NAMES:
        preset = get_preset(name)
        assert preset.name == name
        assert preset.width_px > 0
        assert preset.height_px > 0
        assert preset.gsd_m > 0


def test_preset_dimensions() -> None:
    assert PRESETS["tiny"].width_px == 512
    assert PRESETS["tiny"].height_px == 512
    assert PRESETS["water"].width_px == 6000
    assert PRESETS["water"].height_px == 4000
    assert PRESETS["gaps_rows"].width_px == 6000
    assert PRESETS["gaps_rows"].height_px == 4000
