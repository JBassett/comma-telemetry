"""The update entity for the agent, and the request in the webhook reply."""
import json
from pathlib import Path

import jsonschema
import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.comma_telemetry.const import DOMAIN

from .conftest import WEBHOOK_ID, drive_summary, telemetry

URL = f"/api/webhook/{WEBHOOK_ID}"
ROOT = Path(__file__).resolve().parents[2]
RELEASE = json.loads((ROOT / "custom_components" / "comma_telemetry" / "manifest.json").read_text())["version"]
REPLY_SCHEMA = json.loads((ROOT / "schema" / "reply-v1.schema.json").read_text())


def entity_id(hass, entry):
    return er.async_get(hass).async_get_entity_id("update", DOMAIN, f"{entry.entry_id}_agent_update")


def state(hass, entry):
    return hass.states.get(entity_id(hass, entry))


async def post(hass, client, version="0.0.9", message=None, **agent):
    message = message or telemetry({"device.cpu_temp": 50.0})
    message["agent"] = {"version": version, **agent}
    response = await client.post(URL, json=message)
    await hass.async_block_till_done()
    assert response.status == 200
    reply = await response.json()
    jsonschema.validate(reply, REPLY_SCHEMA)
    return reply.get("update")


async def install(hass, entry):
    await hass.services.async_call("update", "install", {"entity_id": entity_id(hass, entry)}, blocking=True)
    await hass.async_block_till_done()


async def test_an_update_goes_from_request_to_done(hass, setup_entry, hass_client_no_auth):
    entry = await setup_entry()
    client = await hass_client_no_auth()
    assert state(hass, entry).state == "unknown"                          # the agent has not reported yet

    assert await post(hass, client, can_update=True) is None
    offered = state(hass, entry)
    assert offered.state == "on"
    assert offered.attributes["installed_version"] == "0.0.9" and offered.attributes["latest_version"] == RELEASE
    assert offered.attributes["release_url"].endswith(f"/releases/tag/v{RELEASE}")
    assert offered.attributes["in_progress"] is False and offered.attributes["release_summary"] is None

    await install(hass, entry)
    assert state(hass, entry).attributes["in_progress"] is True
    assert "next time it reports" in state(hass, entry).attributes["release_summary"]

    request = await post(hass, client, can_update=True)
    assert request["version"] == RELEASE
    waiting = {**request, "state": "waiting"}
    assert await post(hass, client, can_update=True, update=waiting) == request
    assert "offroad" in state(hass, entry).attributes["release_summary"]
    await post(hass, client, can_update=True, update={**request, "state": "installing"})
    assert "downloading" in state(hass, entry).attributes["release_summary"]

    # The new version's check posts first. It does not count as installed yet.
    assert await post(hass, client, RELEASE, check=True) == request
    assert state(hass, entry).attributes["installed_version"] == "0.0.9"

    assert await post(hass, client, RELEASE, can_update=True) is None
    done = state(hass, entry)
    assert done.state == "off" and done.attributes["in_progress"] is False
    assert done.attributes["installed_version"] == RELEASE


async def test_a_failure_ends_the_request_and_shows_why(hass, setup_entry, hass_client_no_auth, caplog):
    entry = await setup_entry()
    client = await hass_client_no_auth()
    await post(hass, client, can_update=True)
    await install(hass, entry)
    first = await post(hass, client, can_update=True)
    failed = {**first, "state": "failed", "error": "GitHub has no release."}
    assert await post(hass, client, can_update=True, update=failed) is None
    after = state(hass, entry)
    assert after.state == "on" and after.attributes["in_progress"] is False
    assert after.attributes["release_summary"] == "The last attempt failed. GitHub has no release."
    assert "GitHub has no release." in caplog.text

    # The agent repeats the old failure until it learns about the new request.
    await install(hass, entry)
    second = await post(hass, client, can_update=True, update=failed)
    assert second is not None and second["id"] != first["id"]
    assert state(hass, entry).attributes["in_progress"] is True


async def test_an_agent_that_cannot_update_itself_gets_no_install_button(hass, setup_entry, hass_client_no_auth):
    entry = await setup_entry()
    client = await hass_client_no_auth()
    for agent in ({}, {"can_update": False}):                             # an older agent, or turned off on the comma
        await post(hass, client, **agent)
        shown = state(hass, entry)
        assert shown.state == "on" and shown.attributes["supported_features"] == 0
        assert "scripts/deploy.sh" in shown.attributes["release_summary"]
        with pytest.raises(HomeAssistantError):
            await install(hass, entry)
        assert await post(hass, client, **agent) is None


async def test_a_newer_agent_is_not_offered_an_older_version(hass, setup_entry, hass_client_no_auth):
    entry = await setup_entry()
    client = await hass_client_no_auth()
    await post(hass, client, "99.0.0", can_update=True)
    assert state(hass, entry).state == "off"


async def test_a_late_drive_summary_does_not_bring_the_old_version_back(hass, setup_entry, hass_client_no_auth):
    entry = await setup_entry()
    client = await hass_client_no_auth()
    await post(hass, client, RELEASE, can_update=True)
    await post(hass, client, "0.0.9", message=drive_summary())            # written before the update
    assert state(hass, entry).attributes["installed_version"] == RELEASE


async def test_versions_and_requests_survive_a_restart(hass, setup_entry, hass_client_no_auth, hass_storage):
    entry = await setup_entry()
    client = await hass_client_no_auth()
    await post(hass, client, can_update=True)
    await install(hass, entry)
    request = entry.runtime_data.update_request

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    restored = state(hass, entry)
    assert restored.attributes["installed_version"] == "0.0.9" and restored.attributes["in_progress"] is True
    assert await post(hass, await hass_client_no_auth(), can_update=True) == request

    # A request made with another version of the integration is dropped.
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass_storage[f"{DOMAIN}.{entry.entry_id}"]["data"]["update_request"]["version"] = "0.0.8"
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, entry).attributes["in_progress"] is False
