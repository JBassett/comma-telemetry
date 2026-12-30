"""The latest drives card: the drives it loads, what makes it load them, and its script."""
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pytest_homeassistant_custom_component.common import async_capture_events

from custom_components.comma_telemetry.card import CARD_FILE, CARD_URL

from .test_calendar import DIRECTIONS_LINK, END_LINK, START, START_LINK, a_drive, calendar_id, post, zones  # noqa: F401


async def latest(client, entity_id, **request):
    await client.send_json_auto_id({
        "type": "comma_telemetry/latest_drives", "entity_id": entity_id, **{"limit": 25, **request},
    })
    return await client.receive_json()


async def test_the_card_gets_what_it_shows(hass, setup_entry, hass_ws_client, hass_client_no_auth):
    entry = await setup_entry()
    page = await hass_ws_client(hass)
    assert (await latest(page, calendar_id(hass, entry)))["result"] == {"total": 0, "drives": [], "credit": None}

    await post(hass, await hass_client_no_auth(), a_drive())
    result = (await latest(page, calendar_id(hass, entry)))["result"]
    assert result["total"] == 1
    (drive,) = result["drives"]
    links = drive.pop("links")
    assert drive.pop("start").startswith("2026-12-22T")
    assert drive.pop("end").startswith("2026-12-22T")
    assert drive == {
        "id": "drive-1",
        "title": "Truck home → Work",
        "distance": "30.0 km",
        "duration": "30 min",
        "details": [
            {"name": "Speed", "value": "60 km/h average, 110 km/h max"},
            {"name": "Energy used", "value": "10.0 kWh (3.00 km/kWh)"},
            {"name": "Battery", "value": "80.0 % → 70.0 %"},
            {"name": "Engaged", "value": "90 % of the distance"},
            {"name": "Disengagements", "value": "2"},
            {"name": "Steering overrides", "value": "4"},
        ],
    }
    assert [f"{link['name']}: {link['url']}" for link in links] == [START_LINK, END_LINK, DIRECTIONS_LINK]


async def test_the_card_uses_the_configured_unit_system(hass, setup_entry, hass_ws_client, hass_client_no_auth):
    hass.config.units = US_CUSTOMARY_SYSTEM
    entry = await setup_entry()
    page = await hass_ws_client(hass)
    await post(hass, await hass_client_no_auth(), a_drive())
    (drive,) = (await latest(page, calendar_id(hass, entry)))["result"]["drives"]
    assert drive["distance"] == "18.6 mi"


async def test_the_newest_drives_come_first_up_to_the_limit(hass, setup_entry, hass_ws_client, hass_client_no_auth):
    entry = await setup_entry()
    page = await hass_ws_client(hass)
    client = await hass_client_no_auth()
    # A summary can wait on the comma, so drives can arrive out of order.
    for name, hours in (("second", 2), ("fourth", 4), ("first", 1), ("third", 3)):
        await post(hass, client, a_drive(name, start=START + timedelta(hours=hours)))
    await post(hass, client, a_drive("no-times", start_ts=None))

    result = (await latest(page, calendar_id(hass, entry), limit=3))["result"]
    assert [drive["id"] for drive in result["drives"]] == ["fourth", "third", "second"]
    assert result["total"] == 4                                # so the card knows there is one more to load
    result = (await latest(page, calendar_id(hass, entry), limit=50))["result"]
    assert [drive["id"] for drive in result["drives"]] == ["fourth", "third", "second", "first"]


async def test_a_new_drive_changes_the_state_the_card_watches(hass, setup_entry, hass_client_no_auth):
    entry = await setup_entry()
    entity_id = calendar_id(hass, entry)
    assert hass.states.get(entity_id).attributes["drives"] == 0
    changes = async_capture_events(hass, "state_changed")
    client = await hass_client_no_auth()

    await post(hass, client, a_drive())
    await post(hass, client, a_drive())                        # the agent's retry is not a new drive
    seen = [event.data["new_state"] for event in changes if event.data["entity_id"] == entity_id]
    assert [(state.state, state.attributes["drives"]) for state in seen] == [("off", 1)]


@pytest.mark.parametrize(("entity_id", "limit", "code"), [
    ("calendar.someone_else", 25, "not_found"),
    ("sensor.truck_speed", 25, "invalid_format"),
    (None, 0, "invalid_format"),
])
async def test_requests_that_make_no_sense_are_refused(hass, setup_entry, hass_ws_client, entity_id, limit, code):
    entry = await setup_entry()
    reply = await latest(await hass_ws_client(hass), entity_id or calendar_id(hass, entry), limit=limit)
    assert not reply["success"]
    assert reply["error"]["code"] == code


async def test_drives_are_only_for_users_who_can_read_the_calendar(hass, setup_entry, hass_ws_client,
                                                                   hass_admin_user):
    entry = await setup_entry()
    page = await hass_ws_client(hass)
    hass_admin_user.groups = []
    hass_admin_user.mock_policy({"entities": {"domains": {"sensor": True}}})
    reply = await latest(page, calendar_id(hass, entry))
    assert reply["error"]["code"] == "unauthorized"


async def test_the_script_is_served_and_loaded_by_every_dashboard(hass, http, setup_entry, hass_client_no_auth):
    # The frontend itself isn't installed in the test environment.
    hass.config.components.add("frontend")
    with patch("custom_components.comma_telemetry.card.frontend.add_extra_js_url") as add_url:
        await setup_entry()
    (_, url), _ = add_url.call_args
    assert url.startswith(f"{CARD_URL}?v=")

    response = await (await hass_client_no_auth()).get(url)
    assert response.status == 200
    assert "javascript" in response.headers["Content-Type"]
    assert await response.text() == CARD_FILE.read_text()
