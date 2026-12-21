"""Comma Telemetry: vehicle and openpilot data pushed from a comma device.

The device runs a small agent (see agent/ in the repository) that posts JSON
to a webhook this integration registers. Data only flows from the device to
Home Assistant. Nothing here can send commands to the device or the car.
"""
from __future__ import annotations

from homeassistant.components import webhook
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_WEBHOOK_ID, Platform
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .hub import TelemetryHub

PLATFORMS = [Platform.BINARY_SENSOR, Platform.DEVICE_TRACKER, Platform.SENSOR]

type CommaTelemetryConfigEntry = ConfigEntry[TelemetryHub]


async def async_setup_entry(hass: HomeAssistant, entry: CommaTelemetryConfigEntry) -> bool:
    hub = TelemetryHub(hass, entry)
    await hub.async_load()
    entry.runtime_data = hub

    # Before the platforms, so every entity finds its device already linked.
    hub.async_register_devices()

    webhook.async_register(
        hass,
        DOMAIN,
        entry.title,
        entry.data[CONF_WEBHOOK_ID],
        hub.async_handle_webhook,
        allowed_methods=["POST"],
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def _async_options_updated(hass: HomeAssistant, entry: CommaTelemetryConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: CommaTelemetryConfigEntry) -> bool:
    webhook.async_unregister(hass, entry.data[CONF_WEBHOOK_ID])
    entry.runtime_data.async_shutdown()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: CommaTelemetryConfigEntry) -> None:
    await TelemetryHub(hass, entry).async_remove_store()
