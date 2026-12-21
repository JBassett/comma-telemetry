"""Binary sensors: on/off telemetry fields and the device's online state."""
from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import CommaTelemetryConfigEntry
from .catalog import BINARY_SENSOR, COMMA, FIELDS, FieldSpec
from .entity import FieldEntity, HubEntity
from .hub import TelemetryHub


async def async_setup_entry(
    hass: HomeAssistant, entry: CommaTelemetryConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    hub = entry.runtime_data

    @callback
    def add_fields(keys: list[str]) -> None:
        async_add_entities(
            FieldBinarySensor(hub, FIELDS[key]) for key in keys if FIELDS[key].platform == BINARY_SENSOR
        )

    async_add_entities([OnlineBinarySensor(hub)])
    add_fields(sorted(hub.known_keys))
    entry.async_on_unload(async_dispatcher_connect(hass, hub.signal_new_fields, add_fields))


class FieldBinarySensor(FieldEntity, BinarySensorEntity, RestoreEntity):
    def __init__(self, hub: TelemetryHub, spec: FieldSpec) -> None:
        super().__init__(hub, spec)
        if spec.device_class:
            self._attr_device_class = BinarySensorDeviceClass(spec.device_class)
        self._restored: bool | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # Show the last known value across a Home Assistant restart.
        if self.spec.key not in self.hub.values and (last := await self.async_get_last_state()) is not None:
            if last.state in ("on", "off"):
                self._restored = last.state == STATE_ON

    @property
    def is_on(self) -> bool | None:
        value = self.hub.values.get(self.spec.key)
        return value if isinstance(value, bool) else self._restored


class OnlineBinarySensor(HubEntity, BinarySensorEntity):
    """On while the agent has reported recently."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_name = "Online"
    _signal = "status"

    def __init__(self, hub: TelemetryHub) -> None:
        super().__init__(hub, COMMA, "online")

    @property
    def is_on(self) -> bool:
        return self.hub.online
