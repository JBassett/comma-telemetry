"""Base classes shared by the entity platforms."""
from __future__ import annotations

from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity, EntityCategory

from .catalog import FieldSpec
from .hub import TelemetryHub


class HubEntity(Entity):
    """An entity that redraws when the hub announces new data."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    # Which hub signal this entity listens to: "update" or "status".
    _signal = "update"

    def __init__(self, hub: TelemetryHub, device: str, key: str) -> None:
        self.hub = hub
        self._attr_unique_id = f"{hub.entry.entry_id}_{key}"
        self._attr_device_info = hub.device_registry_info(device)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        signal = self.hub.signal_status if self._signal == "status" else self.hub.signal_update
        self.async_on_remove(async_dispatcher_connect(self.hass, signal, self._handle_hub_update))

    @callback
    def _handle_hub_update(self) -> None:
        self.async_write_ha_state()


class FieldEntity(HubEntity):
    """An entity backed by one telemetry field from the catalog."""

    def __init__(self, hub: TelemetryHub, spec: FieldSpec) -> None:
        super().__init__(hub, spec.device, spec.key)
        self.spec = spec
        self._attr_name = spec.name
        self._attr_icon = spec.icon
        if spec.diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
