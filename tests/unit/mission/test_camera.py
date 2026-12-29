"""Camera profile tests for step 14."""

from __future__ import annotations

import pytest

from agridrone.mission.camera import MINI_2, alt_for_gsd, footprint_m, gsd_cm


def test_mini2_camera_profile_and_inverse() -> None:
    gsd = gsd_cm(80.0)
    assert gsd == pytest.approx(2.7483, abs=0.002)
    across, along = footprint_m(80.0)
    assert across == pytest.approx(109.93, abs=0.05)
    assert along == pytest.approx(81.07, abs=0.05)
    assert across > along  # landscape sensor width is across-track
    assert alt_for_gsd(gsd) == pytest.approx(80.0, abs=1e-6)
    assert MINI_2.min_photo_interval_s == 2.0


def test_camera_rejects_non_positive_values() -> None:
    with pytest.raises(ValueError):
        gsd_cm(0)
    with pytest.raises(ValueError):
        footprint_m(-1)
    with pytest.raises(ValueError):
        alt_for_gsd(0)
