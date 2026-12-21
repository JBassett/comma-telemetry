"""Telemetry fields that come from openpilot's own messages.

These work for any car openpilot supports, with no vehicle profile. Each
function takes a capnp reader, or any object with the same attributes, and
returns a dict of fields. Missing attributes are skipped so that schema
differences between forks cost a field instead of a crash.
"""
from __future__ import annotations

import json

MS_TO_KPH = 3.6


def _get(obj, name, default=None):
    try:
        return getattr(obj, name)
    except Exception:
        return default


def car_state_fields(cs) -> dict:
    fields: dict = {}
    speed = _get(cs, "vEgo")
    if speed is not None:
        fields["vehicle.speed"] = float(speed) * MS_TO_KPH
    gear = _get(cs, "gearShifter")
    if gear is not None:
        fields["vehicle.gear"] = str(gear)
    for attr, key in (("doorOpen", "vehicle.door_open"), ("seatbeltUnlatched", "vehicle.seatbelt_unlatched")):
        value = _get(cs, attr)
        if value is not None:
            fields[key] = bool(value)
    cruise = _get(cs, "cruiseState")
    if cruise is not None:
        enabled = bool(_get(cruise, "enabled", False))
        fields["vehicle.cruise_enabled"] = enabled
        set_speed = _get(cruise, "speed")
        if enabled and set_speed:
            fields["vehicle.cruise_set_speed"] = float(set_speed) * MS_TO_KPH
    return fields


def car_state_internal(cs) -> dict:
    """Values the drive tracker needs that are not sent as telemetry."""
    return {"steering_pressed": bool(_get(cs, "steeringPressed", False))}


def selfdrive_fields(ss, cc=None) -> dict:
    fields: dict = {}
    enabled = _get(ss, "enabled")
    if enabled is not None:
        fields["openpilot.engaged"] = bool(enabled)
    state = _get(ss, "state")
    if state is not None:
        fields["openpilot.state"] = str(state)
    experimental = _get(ss, "experimentalMode")
    if experimental is not None:
        fields["openpilot.experimental_mode"] = bool(experimental)
    if cc is not None:
        for attr, key in (("latActive", "openpilot.lat_active"), ("longActive", "openpilot.long_active")):
            value = _get(cc, attr)
            if value is not None:
                fields[key] = bool(value)
    return fields


def device_fields(ds) -> dict:
    fields: dict = {}
    started = _get(ds, "started")
    if started is not None:
        fields["openpilot.onroad"] = bool(started)

    cpu_temps = list(_get(ds, "cpuTempC", None) or [])
    if cpu_temps:
        fields["device.cpu_temp"] = float(max(cpu_temps))
    cpu_usage = list(_get(ds, "cpuUsagePercent", None) or [])
    if cpu_usage:
        fields["device.cpu_usage"] = sum(cpu_usage) / len(cpu_usage)

    for attr, key in (
        ("maxTempC", "device.max_temp"),
        ("memoryUsagePercent", "device.memory_usage"),
        ("freeSpacePercent", "device.free_space"),
        ("powerDrawW", "device.power_draw"),
        ("fanSpeedPercentDesired", "device.fan_speed"),
    ):
        value = _get(ds, attr)
        if value is not None:
            fields[key] = float(value)

    for attr, key in (
        ("thermalStatus", "device.thermal_status"),
        ("networkType", "device.network_type"),
        ("networkStrength", "device.network_strength"),
    ):
        value = _get(ds, attr)
        if value is not None:
            fields[key] = str(value)

    metered = _get(ds, "networkMetered")
    if metered is not None:
        fields["device.network_metered"] = bool(metered)
    return fields


def device_type(ds) -> str | None:
    value = _get(ds, "deviceType")
    return str(value) if value is not None else None


def peripheral_fields(ps) -> dict:
    millivolts = _get(ps, "voltage")
    if millivolts:
        return {"device.input_voltage": float(millivolts) / 1000.0}
    return {}


def gps_fields(gps) -> dict:
    has_fix = bool(_get(gps, "hasFix", False)) or bool(int(_get(gps, "flags", 0) or 0) & 1)
    latitude = _get(gps, "latitude")
    longitude = _get(gps, "longitude")
    if not has_fix or latitude is None or longitude is None:
        return {}
    if latitude == 0 and longitude == 0:
        return {}
    fields = {"location.latitude": float(latitude), "location.longitude": float(longitude)}
    for attr, key, scale in (
        ("altitude", "location.altitude", 1.0),
        ("bearingDeg", "location.heading", 1.0),
        ("speed", "location.speed", MS_TO_KPH),
        ("horizontalAccuracy", "location.accuracy", 1.0),
    ):
        value = _get(gps, attr)
        if value is not None:
            fields[key] = float(value) * scale
    return fields


def fork_stats_fields(usage_state) -> dict:
    """Lifetime counters some forks keep. StarPilot stores them in UsageStatsState."""
    if isinstance(usage_state, (str, bytes)):
        try:
            usage_state = json.loads(usage_state)
        except ValueError:
            return {}
    counters = usage_state.get("counters") if isinstance(usage_state, dict) else None
    if not isinstance(counters, dict):
        return {}
    fields = {}
    for source, key, divisor in (
        ("drives", "fork.drives", 1.0),
        ("meters", "fork.distance", 1000.0),
        ("seconds", "fork.drive_time", 3600.0),
        ("total_lateral_seconds", "fork.lateral_time", 3600.0),
        ("total_longitudinal_seconds", "fork.longitudinal_time", 3600.0),
    ):
        value = counters.get(source)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            fields[key] = value / divisor
    return fields
