"""Per-drive statistics. Pure logic.

A drive runs from the moment openpilot goes onroad (ignition on) until it
goes offroad. The tracker integrates distance and engagement time from the
same fields the agent sends as telemetry.

The comma has no battery-backed clock. It boots at the same wall time every
time and corrects it only once it reaches the network, which is usually after
the drive has started. So the wall clock is read only when the drive ends,
and each drive gets a random ID instead of one made from its start time.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field

# Gaps longer than this are not integrated, so a stalled loop cannot invent distance.
MAX_STEP_S = 3.0
# Shorter or stationary ignition cycles are not reported as drives.
MIN_DURATION_S = 30.0
MIN_DISTANCE_KM = 0.1
# GPS can take a while to start and can drop out before the end. A fix further than
# this from where the drive started or ended does not say where that was.
MAX_FIX_OFFSET_KM = 0.5


def _number(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


@dataclass
class _Drive:
    start_mono: float
    last_mono: float
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    duration_s: float = 0.0
    distance_km: float = 0.0
    engaged_s: float = 0.0
    engaged_km: float = 0.0
    lat_active_s: float = 0.0
    long_active_s: float = 0.0
    disengagements: int = 0
    steering_overrides: int = 0
    max_speed_kph: float = 0.0
    energy_integrated_kwh: float = 0.0
    has_power: bool = False
    energy_start_kwh: float | None = None
    energy_end_kwh: float | None = None
    soc_start: float | None = None
    soc_end: float | None = None
    was_engaged: bool = False
    was_overriding: bool = False
    # (latitude, longitude) of the first and last fix, and the distance driven at each.
    first_fix: tuple[float, float] | None = None
    first_fix_km: float = 0.0
    last_fix: tuple[float, float] | None = None
    last_fix_km: float = 0.0


class DriveTracker:
    def __init__(self) -> None:
        self._drive: _Drive | None = None

    @property
    def active(self) -> bool:
        return self._drive is not None

    def update(self, wall_ts: float, mono: float, fields: dict, internal: dict | None = None) -> dict | None:
        """Feed one sample. Returns a drive summary when a drive just ended."""
        internal = internal or {}
        onroad = bool(fields.get("openpilot.onroad"))

        if self._drive is None:
            if onroad:
                self._drive = _Drive(start_mono=mono, last_mono=mono)
                self._sample(self._drive, 0.0, fields, internal)
            return None

        drive = self._drive
        step = min(max(mono - drive.last_mono, 0.0), MAX_STEP_S)
        drive.last_mono = mono

        if not onroad:
            self._drive = None
            return self._summary(drive, wall_ts, mono)

        self._sample(drive, step, fields, internal)
        return None

    def _sample(self, drive: _Drive, step: float, fields: dict, internal: dict) -> None:
        speed = _number(fields.get("vehicle.speed")) or 0.0
        engaged = bool(fields.get("openpilot.engaged"))
        step_km = speed * step / 3600.0

        drive.duration_s += step
        drive.distance_km += step_km
        drive.max_speed_kph = max(drive.max_speed_kph, speed)
        if engaged:
            drive.engaged_s += step
            drive.engaged_km += step_km
        if fields.get("openpilot.lat_active"):
            drive.lat_active_s += step
        if fields.get("openpilot.long_active"):
            drive.long_active_s += step

        if drive.was_engaged and not engaged:
            drive.disengagements += 1
        drive.was_engaged = engaged

        overriding = engaged and bool(internal.get("steering_pressed"))
        if overriding and not drive.was_overriding:
            drive.steering_overrides += 1
        drive.was_overriding = overriding

        power = _number(fields.get("hv_battery.power"))
        if power is not None:
            drive.has_power = True
            drive.energy_integrated_kwh += power * step / 3600.0

        energy = _number(fields.get("hv_battery.energy_remaining"))
        if energy is not None:
            if drive.energy_start_kwh is None:
                drive.energy_start_kwh = energy
            drive.energy_end_kwh = energy

        soc = _number(fields.get("hv_battery.soc_displayed"))
        if soc is None:
            soc = _number(fields.get("hv_battery.soc"))
        if soc is not None:
            if drive.soc_start is None:
                drive.soc_start = soc
            drive.soc_end = soc

        latitude = _number(fields.get("location.latitude"))
        longitude = _number(fields.get("location.longitude"))
        if latitude is not None and longitude is not None:
            drive.last_fix = (latitude, longitude)
            drive.last_fix_km = drive.distance_km
            if drive.first_fix is None:
                drive.first_fix = drive.last_fix
                drive.first_fix_km = drive.distance_km

    @staticmethod
    def _summary(drive: _Drive, end_ts: float, end_mono: float) -> dict | None:
        if drive.duration_s < MIN_DURATION_S or drive.distance_km < MIN_DISTANCE_KM:
            return None

        # Prefer the pack's own energy counter. Fall back to integrated power.
        energy_used = None
        energy_source = None
        if drive.energy_start_kwh is not None and drive.energy_end_kwh is not None:
            energy_used = drive.energy_start_kwh - drive.energy_end_kwh
            energy_source = "energy_remaining"
        elif drive.has_power:
            energy_used = drive.energy_integrated_kwh
            energy_source = "integrated_power"

        # Elapsed monotonic time, not duration_s, which leaves out stalls.
        start_ts = end_ts - max(end_mono - drive.start_mono, 0.0)
        summary = {
            "id": drive.id,
            "start_ts": round(start_ts, 1),
            "end_ts": round(end_ts, 1),
            "duration_s": round(drive.duration_s, 1),
            "distance_km": round(drive.distance_km, 3),
            "engaged_s": round(drive.engaged_s, 1),
            "engaged_km": round(drive.engaged_km, 3),
            "lat_active_s": round(drive.lat_active_s, 1),
            "long_active_s": round(drive.long_active_s, 1),
            "disengagements": drive.disengagements,
            "steering_overrides": drive.steering_overrides,
            "max_speed_kph": round(drive.max_speed_kph, 1),
        }
        if energy_used is not None:
            summary["energy_used_kwh"] = round(energy_used, 3)
            summary["energy_source"] = energy_source
        if drive.soc_start is not None and drive.soc_end is not None:
            summary["soc_start"] = round(drive.soc_start, 1)
            summary["soc_end"] = round(drive.soc_end, 1)
        if drive.first_fix is not None and drive.first_fix_km <= MAX_FIX_OFFSET_KM:
            summary["start_latitude"] = round(drive.first_fix[0], 6)
            summary["start_longitude"] = round(drive.first_fix[1], 6)
        if drive.last_fix is not None and drive.distance_km - drive.last_fix_km <= MAX_FIX_OFFSET_KM:
            summary["end_latitude"] = round(drive.last_fix[0], 6)
            summary["end_longitude"] = round(drive.last_fix[1], 6)
        return summary
