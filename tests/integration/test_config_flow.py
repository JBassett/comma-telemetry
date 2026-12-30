from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_WEBHOOK_ID
from homeassistant.data_entry_flow import FlowResultType

from custom_components.comma_telemetry.const import (
    CONF_ABRP_API_KEY,
    CONF_ABRP_CAR_MODEL,
    CONF_ABRP_ENABLED,
    CONF_ABRP_INTERVAL,
    CONF_ABRP_TOKEN,
    CONF_PLACES_ENABLED,
    CONF_PLACES_SERVER,
    DEFAULT_PLACES_SERVER,
    DOMAIN,
)

from .conftest import WEBHOOK_ID


async def test_user_flow_creates_an_entry_with_a_webhook(hass, http):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"name": "Truck"})
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Truck"
    webhook_id = result["data"][CONF_WEBHOOK_ID]
    assert len(webhook_id) >= 32
    assert result["description_placeholders"]["webhook_url"].endswith(f"/api/webhook/{webhook_id}")


async def test_two_devices_get_different_webhooks(hass, http):
    ids = set()
    for name in ("Truck", "Car"):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"name": name})
        ids.add(result["data"][CONF_WEBHOOK_ID])
    await hass.async_block_till_done()
    assert len(ids) == 2


async def test_options_require_abrp_credentials(hass, http, setup_entry):
    entry = await setup_entry()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["description_placeholders"]["webhook_url"].endswith(f"/api/webhook/{WEBHOOK_ID}")

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_ABRP_ENABLED: True, CONF_ABRP_INTERVAL: 5}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "abrp_credentials"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_ABRP_ENABLED: True, CONF_ABRP_TOKEN: " token ", CONF_ABRP_API_KEY: "key",
         CONF_ABRP_CAR_MODEL: "ford:f150:23", CONF_ABRP_INTERVAL: 5},
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_ABRP_TOKEN] == "token"
    assert entry.runtime_data.abrp is not None          # the entry reloaded with the exporter on


async def test_place_lookup_is_off_until_turned_on_and_needs_a_web_address(hass, http, setup_entry):
    entry = await setup_entry()
    abrp = {CONF_ABRP_ENABLED: False, CONF_ABRP_INTERVAL: 5}
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert "policies/nominatim" in result["description_placeholders"]["places_policy_url"]
    assert result["data_schema"](abrp) == {
        **abrp, CONF_PLACES_ENABLED: False, CONF_PLACES_SERVER: DEFAULT_PLACES_SERVER,
    }

    for address in ("nominatim.local", "ftp://nominatim.local", "https://", "http://["):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {**abrp, CONF_PLACES_ENABLED: True, CONF_PLACES_SERVER: address}
        )
        assert result["errors"] == {CONF_PLACES_SERVER: "not_a_web_address"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**abrp, CONF_PLACES_ENABLED: True, CONF_PLACES_SERVER: " http://nominatim.local:8080 "}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_PLACES_SERVER] == "http://nominatim.local:8080"
    assert entry.runtime_data.place_lookup is not None
