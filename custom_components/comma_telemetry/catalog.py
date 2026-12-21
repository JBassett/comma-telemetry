"""Every telemetry field the integration knows, and how to present it.

Values arrive in the units listed here. Home Assistant converts them for
display according to the user's unit system.

No Home Assistant imports in this file. The agent's tests load it to check
that vehicle profiles only use known fields.
"""
from __future__ import annotations

from dataclasses import dataclass

VEHICLE = "vehicle"
COMMA = "comma"

SENSOR = "sensor"
BINARY_SENSOR = "binary_sensor"
TRACKER = "tracker"


@dataclass(frozen=True)
class FieldSpec:
    key: str
    name: str
    platform: str
    device: str
    unit: str | None = None
    device_class: str | None = None
    state_class: str | None = None
    precision: int | None = None
    options: tuple[str, ...] | None = None
    diagnostic: bool = False
    icon: str | None = None


def _sensor(key, name, device, **kwargs) -> FieldSpec:
    return FieldSpec(key=key, name=name, platform=SENSOR, device=device, **kwargs)


def _measure(key, name, device, unit, device_class=None, precision=1, **kwargs) -> FieldSpec:
    return _sensor(
        key,
        name,
        device,
        unit=unit,
        device_class=device_class,
        state_class="measurement",
        precision=precision,
        **kwargs,
    )


def _binary(key, name, device, device_class=None, **kwargs) -> FieldSpec:
    return FieldSpec(key=key, name=name, platform=BINARY_SENSOR, device=device, device_class=device_class, **kwargs)


def _tracker(key) -> FieldSpec:
    return FieldSpec(key=key, name=key, platform=TRACKER, device=VEHICLE)


IGNITION_STATES = ("off", "accessory", "run", "start")
GEARS = ("park", "reverse", "neutral", "drive", "sport", "low", "brake", "eco", "manumatic", "unknown")
OPENPILOT_STATES = ("disabled", "preEnabled", "enabled", "softDisabling", "overriding")
THERMAL_STATES = ("ok", "overheated", "critical")
NETWORK_TYPES = ("none", "wifi", "cell2G", "cell3G", "cell4G", "cell5G", "ethernet")
NETWORK_STRENGTHS = ("unknown", "poor", "moderate", "good", "great")
CHARGE_DISPLAY_STATES = (
    "not_ready", "fault", "charger_incompatible", "charger_not_detected", "paused", "scheduled",
    "in_progress", "charging_ac", "charging_dc", "charging_wireless", "maintaining",
    "preconditioning_cabin", "preconditioning_drive", "complete",
)

_FIELDS = (
    # --- vehicle: high voltage battery ---
    _measure("hv_battery.soc_displayed", "Battery", VEHICLE, "%", "battery"),
    _measure("hv_battery.soc", "Battery actual", VEHICLE, "%", precision=2, icon="mdi:battery-heart-variant"),
    _measure("hv_battery.energy_remaining", "Energy remaining", VEHICLE, "kWh", "energy_storage", precision=2),
    _measure("hv_battery.power", "Battery power", VEHICLE, "kW", "power"),
    _measure("hv_battery.voltage", "Battery voltage", VEHICLE, "V", "voltage"),
    _measure("hv_battery.current", "Battery current", VEHICLE, "A", "current"),
    _measure("hv_battery.temp", "Battery temperature", VEHICLE, "°C", "temperature"),
    _measure("hv_battery.cell_temp_min", "Battery cell temperature min", VEHICLE, "°C", "temperature", precision=0),
    _measure("hv_battery.cell_temp_max", "Battery cell temperature max", VEHICLE, "°C", "temperature", precision=0),
    _measure("hv_battery.coolant_temp", "Battery coolant temperature", VEHICLE, "°C", "temperature"),
    # --- vehicle: charging ---
    _binary("charging.active", "Charging", VEHICLE, "battery_charging"),
    _binary("charging.dc_fast", "DC fast charging", VEHICLE, icon="mdi:ev-plug-ccs1"),
    _binary("charging.plugged_in", "Plugged in", VEHICLE, "plug"),
    _sensor("charging.status_code", "Charger status code", VEHICLE, diagnostic=True, icon="mdi:numeric"),
    _sensor(
        "charging.display_status", "Charge status", VEHICLE, device_class="enum", options=CHARGE_DISPLAY_STATES
    ),
    _measure("charging.power_available", "Charger power available", VEHICLE, "kW", "power"),
    _measure("charging.dc_current_limit", "DC charge current limit", VEHICLE, "A", "current"),
    _measure("charging.target_soc", "Charge target", VEHICLE, "%", precision=0, icon="mdi:battery-charging-high"),
    _measure("charging.time_to_full", "Time to charge complete", VEHICLE, "min", "duration", precision=0),
    # --- vehicle: driving ---
    _measure("vehicle.speed", "Speed", VEHICLE, "km/h", "speed", precision=0),
    _sensor("vehicle.gear", "Gear", VEHICLE, device_class="enum", options=GEARS, icon="mdi:car-shift-pattern"),
    _sensor(
        "vehicle.ignition", "Ignition", VEHICLE, device_class="enum", options=IGNITION_STATES, icon="mdi:key-variant"
    ),
    _sensor(
        "vehicle.odometer", "Odometer", VEHICLE, unit="km", device_class="distance",
        state_class="total_increasing", precision=0,
    ),
    _measure("vehicle.range_estimated", "Estimated range", VEHICLE, "km", "distance", precision=0),
    _measure("vehicle.cruise_set_speed", "Cruise set speed", VEHICLE, "km/h", "speed", precision=0),
    _binary("vehicle.cruise_enabled", "Cruise control", VEHICLE, icon="mdi:car-cruise-control"),
    _binary("vehicle.door_open", "Door", VEHICLE, "door"),
    _binary("vehicle.seatbelt_unlatched", "Driver seatbelt unlatched", VEHICLE, icon="mdi:seatbelt"),
    # --- vehicle: temperatures and the rest ---
    _measure("vehicle.outside_temp", "Outside temperature", VEHICLE, "°C", "temperature"),
    _measure("vehicle.cabin_temp", "Cabin temperature", VEHICLE, "°C", "temperature"),
    _measure("motor.coil_temp", "Motor coil temperature", VEHICLE, "°C", "temperature", precision=0),
    _measure("motor.inverter_temp", "Motor inverter temperature", VEHICLE, "°C", "temperature", precision=0),
    _measure("lv_battery.soc", "12 V battery", VEHICLE, "%", "battery", precision=0),
    _measure("lv_battery.voltage", "12 V battery voltage", VEHICLE, "V", "voltage", precision=2),
    _measure("grille.shutter_position", "Grille shutter position", VEHICLE, "%", precision=0, icon="mdi:air-filter"),
    _measure("tires.fl_pressure", "Tire pressure front left", VEHICLE, "kPa", "pressure", precision=0),
    _measure("tires.fr_pressure", "Tire pressure front right", VEHICLE, "kPa", "pressure", precision=0),
    _measure("tires.rl_pressure", "Tire pressure rear left", VEHICLE, "kPa", "pressure", precision=0),
    _measure("tires.rr_pressure", "Tire pressure rear right", VEHICLE, "kPa", "pressure", precision=0),
    # --- vehicle: location, shown through the device tracker ---
    _tracker("location.latitude"),
    _tracker("location.longitude"),
    _tracker("location.altitude"),
    _tracker("location.heading"),
    _tracker("location.speed"),
    _tracker("location.accuracy"),
    # --- comma: openpilot ---
    _binary("openpilot.onroad", "Onroad", COMMA, "running"),
    _binary("openpilot.engaged", "Engaged", COMMA, icon="mdi:steering"),
    _binary("openpilot.lat_active", "Lateral control active", COMMA, icon="mdi:steering"),
    _binary("openpilot.long_active", "Longitudinal control active", COMMA, icon="mdi:speedometer"),
    _binary("openpilot.experimental_mode", "Experimental mode", COMMA, icon="mdi:flask"),
    _sensor("openpilot.state", "openpilot state", COMMA, device_class="enum", options=OPENPILOT_STATES),
    # --- comma: device health ---
    _measure("device.cpu_temp", "CPU temperature", COMMA, "°C", "temperature", diagnostic=True),
    _measure("device.max_temp", "Max temperature", COMMA, "°C", "temperature", diagnostic=True),
    _measure("device.cpu_usage", "CPU usage", COMMA, "%", precision=0, diagnostic=True, icon="mdi:cpu-64-bit"),
    _measure("device.memory_usage", "Memory usage", COMMA, "%", precision=0, diagnostic=True, icon="mdi:memory"),
    _measure("device.free_space", "Free storage", COMMA, "%", precision=0, diagnostic=True, icon="mdi:harddisk"),
    _measure("device.fan_speed", "Fan speed", COMMA, "%", precision=0, diagnostic=True, icon="mdi:fan"),
    _measure("device.power_draw", "Power draw", COMMA, "W", "power", diagnostic=True),
    _measure("device.input_voltage", "Input voltage", COMMA, "V", "voltage", precision=2),
    _sensor(
        "device.thermal_status", "Thermal status", COMMA, device_class="enum", options=THERMAL_STATES, diagnostic=True
    ),
    _sensor(
        "device.network_type", "Network type", COMMA, device_class="enum", options=NETWORK_TYPES, diagnostic=True
    ),
    _sensor(
        "device.network_strength", "Network strength", COMMA, device_class="enum", options=NETWORK_STRENGTHS,
        diagnostic=True,
    ),
    _binary("device.network_metered", "Metered network", COMMA, diagnostic=True, icon="mdi:signal-cellular-2"),
    # --- comma: the telemetry agent itself ---
    _measure("agent.cpu_usage", "Agent CPU usage", COMMA, "%", diagnostic=True, icon="mdi:cpu-64-bit"),
    # --- comma: lifetime counters kept by the fork itself ---
    _sensor("fork.drives", "Fork drives", COMMA, state_class="total_increasing", precision=0, icon="mdi:counter"),
    _sensor(
        "fork.distance", "Fork distance", COMMA, unit="km", device_class="distance",
        state_class="total_increasing", precision=0,
    ),
    _sensor(
        "fork.drive_time", "Fork drive time", COMMA, unit="h", device_class="duration",
        state_class="total_increasing", precision=1,
    ),
    _sensor(
        "fork.lateral_time", "Fork lateral control time", COMMA, unit="h", device_class="duration",
        state_class="total_increasing", precision=1,
    ),
    _sensor(
        "fork.longitudinal_time", "Fork longitudinal control time", COMMA, unit="h", device_class="duration",
        state_class="total_increasing", precision=1,
    ),
)

FIELDS: dict[str, FieldSpec] = {spec.key: spec for spec in _FIELDS}

if len(FIELDS) != len(_FIELDS):
    raise RuntimeError("duplicate field key in catalog")
