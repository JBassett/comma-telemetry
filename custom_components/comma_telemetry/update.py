"""The agent on the comma, as software Home Assistant can update.

The agent and this integration are released together, so the version on offer is
the one of the installed integration. Installing only leaves a request, which goes
out with the reply to the agent's next post. The agent does the rest.
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.update import UpdateEntity, UpdateEntityFeature
from homeassistant.const import STATE_ON, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import CommaTelemetryConfigEntry
from .catalog import COMMA
from .const import RELEASE_URL
from .entity import HubEntity
from .hub import TelemetryHub


async def async_setup_entry(
    hass: HomeAssistant, entry: CommaTelemetryConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([AgentUpdate(entry.runtime_data)])


class AgentUpdate(HubEntity, UpdateEntity):
    _attr_name = "Agent"
    _attr_title = "Comma Telemetry agent"
    _attr_entity_category = EntityCategory.CONFIG
    _signal = "status"

    def __init__(self, hub: TelemetryHub) -> None:
        super().__init__(hub, COMMA, "agent_update")
        self._attr_latest_version = hub.release
        self._attr_release_url = RELEASE_URL.format(version=hub.release)

    @property
    def installed_version(self) -> str | None:
        return self.hub.agent_version

    @property
    def supported_features(self) -> UpdateEntityFeature:
        if self.hub.agent_can_update:
            return UpdateEntityFeature.INSTALL | UpdateEntityFeature.PROGRESS
        return UpdateEntityFeature(0)

    @property
    def in_progress(self) -> bool:
        return self.hub.update_request is not None

    @property
    def release_summary(self) -> str | None:
        """Where the update stands. Home Assistant shows this next to the versions."""
        request, reported = self.hub.update_request, self.hub.agent_update
        if request is not None:
            if reported.get("id") != request["id"]:
                return "Requested. The comma picks this up the next time it reports."
            if reported.get("state") == "waiting":
                return "The comma installs this version once openpilot is offroad."
            return "The comma is downloading and checking this version."
        if self.state != STATE_ON:
            return None
        if not self.hub.agent_can_update:
            return (
                "This agent can't install updates from Home Assistant. "
                "Update it from a computer with scripts/deploy.sh."
            )
        if reported.get("state") == "failed" and reported.get("version") == self.latest_version:
            return f"The last attempt failed. {reported.get('error', '')}".strip()
        return None

    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        await self.hub.async_request_agent_update()
