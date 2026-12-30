"""Diagnostics download, with secrets and location removed."""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_WEBHOOK_ID
from homeassistant.core import HomeAssistant

from . import CommaTelemetryConfigEntry
from .const import CONF_ABRP_API_KEY, CONF_ABRP_TOKEN, CONF_PLACES_SERVER

TO_REDACT = {
    CONF_WEBHOOK_ID,
    CONF_ABRP_TOKEN,
    CONF_ABRP_API_KEY,
    CONF_PLACES_SERVER,
    "id",
    "location.latitude",
    "location.longitude",
    "start_latitude",
    "start_longitude",
    "end_latitude",
    "end_longitude",
}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: CommaTelemetryConfigEntry) -> dict[str, Any]:
    hub = entry.runtime_data
    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": async_redact_data(dict(entry.options), TO_REDACT),
        },
        "agent_version": hub.agent_version,
        "agent_can_update": hub.agent_can_update,
        "agent_update": hub.agent_update,
        "agent_update_request": hub.update_request,
        "device": async_redact_data(hub.device_info, TO_REDACT),
        "vehicle": hub.vehicle_info,
        "online": hub.online,
        "last_seen": hub.last_seen.isoformat() if hub.last_seen else None,
        "known_fields": sorted(hub.known_keys),
        "unknown_fields": sorted(hub.unknown_keys),
        "values": async_redact_data(dict(hub.values), TO_REDACT),
        "totals": hub.totals,
        "last_drive": async_redact_data(hub.last_drive, TO_REDACT) if hub.last_drive else None,
        "drives_saved": len(hub.drives),
        "places_saved": len(hub.places),
        "place_lookup": None if hub.place_lookup is None else {"last_error": hub.place_lookup.last_error},
        "abrp": None
        if hub.abrp is None
        else {
            "last_success": hub.abrp.last_success.isoformat() if hub.abrp.last_success else None,
            "last_error": hub.abrp.last_error,
            "points_sent": hub.abrp.sent,
        },
    }
