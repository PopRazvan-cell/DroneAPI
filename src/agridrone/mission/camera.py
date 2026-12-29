"""DJI Mini 2 camera profile and photogrammetry helpers (step 14)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CameraProfile:
    """Physical camera geometry used by the mission grid planner."""

    name: str
    sensor_width_mm: float
    sensor_height_mm: float
    focal_length_mm: float
    image_width_px: int
    image_height_px: int
    min_photo_interval_s: float = 2.0

    def gsd_cm(self, altitude_m: float) -> float:
        """Ground sample distance in cm/pixel at an altitude above takeoff."""
        self._validate_altitude(altitude_m)
        gsd_m = altitude_m * self.sensor_width_mm / (self.focal_length_mm * self.image_width_px)
        return gsd_m * 100.0

    def footprint_m(self, altitude_m: float) -> tuple[float, float]:
        """Return ``(across_m, along_m)`` camera footprint at the ground."""
        self._validate_altitude(altitude_m)
        across = altitude_m * self.sensor_width_mm / self.focal_length_mm
        along = altitude_m * self.sensor_height_mm / self.focal_length_mm
        return across, along

    def alt_for_gsd(self, gsd_cm: float) -> float:
        """Return flight altitude in metres that gives ``gsd_cm`` cm/pixel."""
        if gsd_cm <= 0:
            raise ValueError("GSD must be positive")
        gsd_m = gsd_cm / 100.0
        return gsd_m * self.focal_length_mm * self.image_width_px / self.sensor_width_mm

    @staticmethod
    def _validate_altitude(altitude_m: float) -> None:
        if altitude_m <= 0:
            raise ValueError("Altitude must be positive")


# DJI Mini 2 / FC7303 camera, per docs/dev-plan/14-mission-planner.md.
MINI_2 = CameraProfile(
    name="DJI Mini 2",
    sensor_width_mm=6.17,
    sensor_height_mm=4.55,
    focal_length_mm=4.49,
    image_width_px=4000,
    image_height_px=3000,
    min_photo_interval_s=2.0,
)


def gsd_cm(altitude_m: float, camera: CameraProfile = MINI_2) -> float:
    """Ground sample distance in cm/pixel."""
    return camera.gsd_cm(altitude_m)


def footprint_m(altitude_m: float, camera: CameraProfile = MINI_2) -> tuple[float, float]:
    """Camera footprint in metres as ``(across_track, along_track)``."""
    return camera.footprint_m(altitude_m)


def alt_for_gsd(gsd: float, camera: CameraProfile = MINI_2) -> float:
    """Altitude in metres needed for a desired GSD in cm/pixel."""
    return camera.alt_for_gsd(gsd)
