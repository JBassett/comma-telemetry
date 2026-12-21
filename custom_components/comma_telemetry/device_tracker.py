"""Device tracker for the vehicle's last reported position."""
from __future__ import annotations

from typing import Any

from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.const import ATTR_GPS_ACCURACY, ATTR_LATITUDE, ATTR_LONGITUDE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import CommaTelemetryConfigEntry
from .catalog import VEHICLE
from .entity import HubEntity
from .hub import TelemetryHub


async def async_setup_entry(
    hass: HomeAssistant, entry: CommaTelemetryConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([VehicleTracker(entry.runtime_data)])


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


class VehicleTracker(HubEntity, TrackerEntity, RestoreEntity):
    """GPS only runs while driving, so this keeps the last fix while parked."""

    _attr_name = "Location"

    def __init__(self, hub: TelemetryHub) -> None:
        super().__init__(hub, VEHICLE, "location")
        self._restored: dict[str, float | None] = {}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if "location.latitude" not in self.hub.values and (last := await self.async_get_last_state()) is not None:
            self._restored = {
                "location.latitude": _number(last.attributes.get(ATTR_LATITUDE)),
                "location.longitude": _number(last.attributes.get(ATTR_LONGITUDE)),
                "location.accuracy": _number(last.attributes.get(ATTR_GPS_ACCURACY)),
            }

    def _value(self, key: str) -> float | None:
        value = _number(self.hub.values.get(key))
        return value if value is not None else self._restored.get(key)

    @property
    def source_type(self) -> SourceType:
        return SourceType.GPS

    @property
    def latitude(self) -> float | None:
        return self._value("location.latitude")

    @property
    def longitude(self) -> float | None:
        return self._value("location.longitude")

    @property
    def location_accuracy(self) -> float:
        return self._value("location.accuracy") or 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attributes = {
            "heading": self._value("location.heading"),
            "altitude": self._value("location.altitude"),
            "speed": self._value("location.speed"),
        }
        return {key: value for key, value in attributes.items() if value is not None}
