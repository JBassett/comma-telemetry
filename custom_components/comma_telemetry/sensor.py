"""Sensors: telemetry fields, drive statistics and status."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfEnergy, UnitOfLength, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from . import CommaTelemetryConfigEntry
from .catalog import COMMA, FIELDS, SENSOR, FieldSpec
from .entity import FieldEntity, HubEntity
from .hub import TelemetryHub

KM_PER_MILE = 1.609344


async def async_setup_entry(
    hass: HomeAssistant, entry: CommaTelemetryConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    hub = entry.runtime_data

    @callback
    def add_fields(keys: list[str]) -> None:
        async_add_entities(FieldSensor(hub, FIELDS[key]) for key in keys if FIELDS[key].platform == SENSOR)

    entities: list[SensorEntity] = [LastSeenSensor(hub), EfficiencySensor(hub)]
    entities.extend(DriveSensor(hub, description) for description in DRIVE_SENSORS)
    if hub.abrp is not None:
        entities.append(AbrpLastSentSensor(hub))
    async_add_entities(entities)

    add_fields(sorted(hub.known_keys))
    entry.async_on_unload(async_dispatcher_connect(hass, hub.signal_new_fields, add_fields))


class FieldSensor(FieldEntity, RestoreSensor):
    """One telemetry field. Keeps its last value while the car is asleep."""

    def __init__(self, hub: TelemetryHub, spec: FieldSpec) -> None:
        super().__init__(hub, spec)
        self._attr_native_unit_of_measurement = spec.unit
        self._attr_suggested_display_precision = spec.precision
        if spec.device_class:
            self._attr_device_class = SensorDeviceClass(spec.device_class)
        if spec.state_class:
            self._attr_state_class = SensorStateClass(spec.state_class)
        if spec.options:
            self._attr_options = list(spec.options)
        self._restored: Any = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self.spec.key not in self.hub.values and (last := await self.async_get_last_sensor_data()) is not None:
            self._restored = last.native_value

    @property
    def native_value(self) -> Any:
        value = self.hub.values.get(self.spec.key, self._restored)
        if self.spec.options is not None and value not in self.spec.options:
            # A value this version does not know. Unknown is better than an error.
            return None
        return value


class LastSeenSensor(HubEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_name = "Last seen"

    def __init__(self, hub: TelemetryHub) -> None:
        super().__init__(hub, COMMA, "last_seen")

    @property
    def native_value(self) -> datetime | None:
        # Whole minutes, so a message every two seconds does not fill the recorder.
        seen = self.hub.last_seen
        return seen.replace(second=0, microsecond=0) if seen else None


class AbrpLastSentSensor(HubEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_name = "ABRP last sent"
    _signal = "status"

    def __init__(self, hub: TelemetryHub) -> None:
        super().__init__(hub, COMMA, "abrp_last_sent")

    @property
    def native_value(self) -> datetime | None:
        return self.hub.abrp.last_success if self.hub.abrp else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if self.hub.abrp is None:
            return {}
        return {"last_error": self.hub.abrp.last_error, "points_sent": self.hub.abrp.sent}


@dataclass(frozen=True, kw_only=True)
class DriveSensorDescription(SensorEntityDescription):
    value_fn: Callable[[TelemetryHub], float | int | None]


def _last(key: str, scale: float = 1.0) -> Callable[[TelemetryHub], float | None]:
    def value(hub: TelemetryHub) -> float | None:
        raw = (hub.last_drive or {}).get(key)
        return raw * scale if isinstance(raw, (int, float)) and not isinstance(raw, bool) else None

    return value


def _share(part: str, whole: str) -> Callable[[TelemetryHub], float | None]:
    def value(hub: TelemetryHub) -> float | None:
        drive = hub.last_drive or {}
        total = drive.get(whole)
        if not isinstance(total, (int, float)) or total <= 0:
            return None
        return min(100.0, 100.0 * drive.get(part, 0) / total)

    return value


def _lifetime_share(hub: TelemetryHub) -> float | None:
    distance = hub.totals["distance_km"]
    return min(100.0, 100.0 * hub.totals["engaged_km"] / distance) if distance > 0 else None


DRIVE_SENSORS: tuple[DriveSensorDescription, ...] = (
    # --- the most recent drive ---
    DriveSensorDescription(
        key="last_drive_distance", name="Last drive distance", native_unit_of_measurement=UnitOfLength.KILOMETERS,
        device_class=SensorDeviceClass.DISTANCE, suggested_display_precision=1, value_fn=_last("distance_km"),
    ),
    DriveSensorDescription(
        key="last_drive_duration", name="Last drive duration", native_unit_of_measurement=UnitOfTime.MINUTES,
        device_class=SensorDeviceClass.DURATION, suggested_display_precision=0, value_fn=_last("duration_s", 1 / 60),
    ),
    DriveSensorDescription(
        key="last_drive_engaged_time", name="Last drive engaged time share", native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=0, icon="mdi:steering", value_fn=_share("engaged_s", "duration_s"),
    ),
    DriveSensorDescription(
        key="last_drive_engaged_distance", name="Last drive engaged distance share",
        native_unit_of_measurement=PERCENTAGE, suggested_display_precision=0, icon="mdi:steering",
        value_fn=_share("engaged_km", "distance_km"),
    ),
    DriveSensorDescription(
        key="last_drive_disengagements", name="Last drive disengagements", icon="mdi:hand-back-left",
        value_fn=_last("disengagements"),
    ),
    DriveSensorDescription(
        key="last_drive_steering_overrides", name="Last drive steering overrides", icon="mdi:steering",
        value_fn=_last("steering_overrides"),
    ),
    DriveSensorDescription(
        key="last_drive_energy", name="Last drive energy used", native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=1, icon="mdi:lightning-bolt", value_fn=_last("energy_used_kwh"),
    ),
    # --- lifetime totals, built up from drive summaries ---
    DriveSensorDescription(
        key="lifetime_drives", name="Drives", state_class=SensorStateClass.TOTAL_INCREASING, icon="mdi:counter",
        suggested_display_precision=0, value_fn=lambda hub: hub.totals["drives"],
    ),
    DriveSensorDescription(
        key="lifetime_distance", name="Distance driven", native_unit_of_measurement=UnitOfLength.KILOMETERS,
        device_class=SensorDeviceClass.DISTANCE, state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=0, value_fn=lambda hub: hub.totals["distance_km"],
    ),
    DriveSensorDescription(
        key="lifetime_engaged_distance", name="Distance engaged", native_unit_of_measurement=UnitOfLength.KILOMETERS,
        device_class=SensorDeviceClass.DISTANCE, state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=0, value_fn=lambda hub: hub.totals["engaged_km"],
    ),
    DriveSensorDescription(
        key="lifetime_drive_time", name="Drive time", native_unit_of_measurement=UnitOfTime.HOURS,
        device_class=SensorDeviceClass.DURATION, state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=1, value_fn=lambda hub: hub.totals["drive_time_h"],
    ),
    DriveSensorDescription(
        key="lifetime_engaged_time", name="Engaged time", native_unit_of_measurement=UnitOfTime.HOURS,
        device_class=SensorDeviceClass.DURATION, state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=1, value_fn=lambda hub: hub.totals["engaged_time_h"],
    ),
    DriveSensorDescription(
        key="lifetime_disengagements", name="Disengagements", state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:hand-back-left", suggested_display_precision=0, value_fn=lambda hub: hub.totals["disengagements"],
    ),
    DriveSensorDescription(
        key="lifetime_energy", name="Driving energy used", native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY, state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=1, value_fn=lambda hub: hub.totals["energy_used_kwh"],
    ),
    DriveSensorDescription(
        key="lifetime_engaged_share", name="Engaged distance share", native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT, suggested_display_precision=0, icon="mdi:steering",
        value_fn=_lifetime_share,
    ),
)


class DriveSensor(HubEntity, SensorEntity):
    entity_description: DriveSensorDescription

    def __init__(self, hub: TelemetryHub, description: DriveSensorDescription) -> None:
        super().__init__(hub, COMMA, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | int | None:
        return self.entity_description.value_fn(self.hub)


class EfficiencySensor(HubEntity, SensorEntity):
    """Efficiency of the last drive, in the distance unit Home Assistant is set to."""

    _attr_name = "Last drive efficiency"
    _attr_icon = "mdi:leaf"
    _attr_suggested_display_precision = 2

    def __init__(self, hub: TelemetryHub) -> None:
        super().__init__(hub, COMMA, "last_drive_efficiency")

    @property
    def _miles(self) -> bool:
        return self.hass.config.units is US_CUSTOMARY_SYSTEM

    @property
    def native_unit_of_measurement(self) -> str:
        return "mi/kWh" if self._miles else "km/kWh"

    @property
    def native_value(self) -> float | None:
        drive = self.hub.last_drive or {}
        distance, energy = drive.get("distance_km"), drive.get("energy_used_kwh")
        if not isinstance(distance, (int, float)) or not isinstance(energy, (int, float)) or energy <= 0:
            return None
        per_kwh = distance / energy
        return per_kwh / KM_PER_MILE if self._miles else per_kwh
