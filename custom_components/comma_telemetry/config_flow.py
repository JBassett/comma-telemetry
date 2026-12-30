"""Config and options flows."""
from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

import voluptuous as vol
from homeassistant.components import webhook
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_NAME, CONF_WEBHOOK_ID
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import (
    CONF_ABRP_API_KEY,
    CONF_ABRP_CAR_MODEL,
    CONF_ABRP_ENABLED,
    CONF_ABRP_INTERVAL,
    CONF_ABRP_TOKEN,
    CONF_PLACES_ENABLED,
    CONF_PLACES_SERVER,
    DEFAULT_ABRP_INTERVAL,
    DEFAULT_PLACES_SERVER,
    DOMAIN,
    PLACES_POLICY_URL,
)

DEFAULT_NAME = "comma"


def webhook_url(hass: HomeAssistant, webhook_id: str) -> str:
    """Best URL for the device to post to. External first: the car is usually away."""
    path = webhook.async_generate_path(webhook_id)
    try:
        base = get_url(hass, prefer_external=True, allow_cloud=False)
    except NoURLAvailableError:
        return f"https://YOUR-HOME-ASSISTANT{path}"
    return f"{base}{path}"


def _is_web_address(value: str) -> bool:
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname)


class CommaTelemetryConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(
                step_id="user",
                data_schema=vol.Schema({vol.Required(CONF_NAME, default=DEFAULT_NAME): str}),
            )
        webhook_id = webhook.async_generate_id()
        return self.async_create_entry(
            title=user_input[CONF_NAME].strip() or DEFAULT_NAME,
            data={CONF_WEBHOOK_ID: webhook_id},
            description_placeholders={"webhook_url": webhook_url(self.hass, webhook_id)},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return CommaTelemetryOptionsFlow()


class CommaTelemetryOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        current = dict(self.config_entry.options)
        if user_input is not None:
            cleaned = {key: value.strip() if isinstance(value, str) else value for key, value in user_input.items()}
            if cleaned.get(CONF_ABRP_ENABLED) and not (cleaned.get(CONF_ABRP_TOKEN) and cleaned.get(CONF_ABRP_API_KEY)):
                errors["base"] = "abrp_credentials"
            if not _is_web_address(cleaned.get(CONF_PLACES_SERVER) or DEFAULT_PLACES_SERVER):
                errors[CONF_PLACES_SERVER] = "not_a_web_address"
            if errors:
                current = cleaned
            else:
                return self.async_create_entry(data={key: value for key, value in cleaned.items() if value != ""})

        def suggested(key: str) -> dict[str, Any]:
            return {"suggested_value": current.get(key)}

        schema = vol.Schema(
            {
                vol.Required(CONF_ABRP_ENABLED, default=bool(current.get(CONF_ABRP_ENABLED, False))): bool,
                vol.Optional(CONF_ABRP_TOKEN, description=suggested(CONF_ABRP_TOKEN)): str,
                vol.Optional(CONF_ABRP_API_KEY, description=suggested(CONF_ABRP_API_KEY)): str,
                vol.Optional(CONF_ABRP_CAR_MODEL, description=suggested(CONF_ABRP_CAR_MODEL)): str,
                vol.Required(
                    CONF_ABRP_INTERVAL, default=int(current.get(CONF_ABRP_INTERVAL, DEFAULT_ABRP_INTERVAL))
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=60)),
                vol.Required(CONF_PLACES_ENABLED, default=bool(current.get(CONF_PLACES_ENABLED, False))): bool,
                vol.Optional(
                    CONF_PLACES_SERVER, default=current.get(CONF_PLACES_SERVER) or DEFAULT_PLACES_SERVER
                ): str,
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "webhook_url": webhook_url(self.hass, self.config_entry.data[CONF_WEBHOOK_ID]),
                "places_policy_url": PLACES_POLICY_URL,
            },
        )
