"""Names for places outside the zones: what is asked, how often, and where the names show."""
import asyncio
import time
from datetime import timedelta

import pytest
from aiohttp import ClientConnectionError
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse

from custom_components.comma_telemetry import places
from custom_components.comma_telemetry.const import CONF_PLACES_ENABLED, CONF_PLACES_SERVER, DEFAULT_PLACES_SERVER
from custom_components.comma_telemetry.diagnostics import async_get_config_entry_diagnostics
from custom_components.comma_telemetry.places import ATTRIBUTION, PlaceLookup, place_name

from .test_calendar import HOME, START, a_drive, calendar_id, events, post
from .test_card import latest

ON = {CONF_PLACES_ENABLED: True}
SHOP = (40.4, -75.4)
LAKE = (40.6, -75.6)
ADDRESSES = {
    SHOP: {"address": {"road": "Main Street", "town": "Springfield", "county": "Some County"}},
    LAKE: {"address": {"county": "Lake County"}},
}
NOTHING_THERE = {"error": "Unable to geocode"}


def starts(position):
    return {"start_latitude": position[0], "start_longitude": position[1]}


def ends(position):
    return {"end_latitude": position[0], "end_longitude": position[1]}


@pytest.fixture(autouse=True)
def zones(hass_storage):
    """Zones from the UI. The integration itself has to see to it that they are loaded."""
    hass_storage["zone"] = {"version": 1, "minor_version": 1, "key": "zone", "data": {"items": [
        {"id": "truck_home", "name": "Truck home", **HOME, "radius": 100, "passive": False},
    ]}}


@pytest.fixture(autouse=True)
def no_pause(monkeypatch):
    monkeypatch.setattr(places, "SECONDS_BETWEEN_REQUESTS", 0.0)


@pytest.fixture
def server(aioclient_mock):
    """A Nominatim server. Holds the positions it was asked about, in order."""
    asked = []

    async def answer(method, url, _data):
        position = (float(url.query["lat"]), float(url.query["lon"]))
        asked.append(position)
        return AiohttpClientMockResponse(method, url, json=ADDRESSES.get(position, NOTHING_THERE))

    aioclient_mock.get(f"{DEFAULT_PLACES_SERVER}/reverse", side_effect=answer)
    return asked


async def settle(hass):
    await hass.async_block_till_done(wait_background_tasks=True)


async def titles(hass, page, entry):
    result = (await latest(page, calendar_id(hass, entry)))["result"]
    return [drive["title"] for drive in result["drives"]]


async def test_nothing_is_sent_unless_the_user_turns_it_on(hass, setup_entry, hass_client_no_auth, server):
    entry = await setup_entry()
    await post(hass, await hass_client_no_auth(), a_drive(**ends(SHOP)))
    await settle(hass)
    assert server == []
    assert "attribution" not in hass.states.get(calendar_id(hass, entry)).attributes


async def test_a_place_outside_the_zones_gets_its_road_and_town(
    hass, setup_entry, hass_ws_client, hass_client, hass_client_no_auth, server, aioclient_mock
):
    entry = await setup_entry(ON)
    page = await hass_ws_client(hass)
    await post(hass, await hass_client_no_auth(), a_drive(**ends(SHOP)))
    await settle(hass)

    assert server == [SHOP]                                    # and not the start, which is in a zone
    _method, url, _data, headers = aioclient_mock.mock_calls[0]
    assert dict(url.query) == {"format": "jsonv2", "layer": "address", "zoom": "17", "lat": "40.4000",
                               "lon": "-75.4000"}
    assert "comma-telemetry" in headers["User-Agent"]
    assert headers["Accept-Language"] == "en"

    result = (await latest(page, calendar_id(hass, entry)))["result"]
    assert result["drives"][0]["title"] == "Truck home → Main Street, Springfield"
    assert result["credit"] == {"name": ATTRIBUTION, "url": "https://www.openstreetmap.org/copyright"}
    (event,) = await events(hass, hass_client, entry)
    assert event["summary"] == "Truck home → Main Street, Springfield (30.0 km)"
    assert event["location"] == "Main Street, Springfield"
    assert ATTRIBUTION in event["description"].splitlines()[-1]
    assert hass.states.get(calendar_id(hass, entry)).attributes["attribution"] == ATTRIBUTION


async def test_a_name_that_comes_in_changes_the_state_the_card_watches(
    hass, setup_entry, hass_client_no_auth, server
):
    entry = await setup_entry(ON)
    client = await hass_client_no_auth()
    await post(hass, client, a_drive(**ends(SHOP)))
    await settle(hass)
    before = hass.states.get(calendar_id(hass, entry))
    await post(hass, client, a_drive("drive-2", **ends(LAKE)))
    await settle(hass)
    after = hass.states.get(calendar_id(hass, entry))
    assert (before.attributes["places_looked_up"], after.attributes["places_looked_up"]) == (1, 2)


async def test_no_place_is_looked_up_twice(hass, setup_entry, hass_ws_client, hass_client_no_auth, server):
    entry = await setup_entry(ON)
    page = await hass_ws_client(hass)
    client = await hass_client_no_auth()
    await post(hass, client, a_drive("there", **ends(SHOP)))
    # The next drive starts there, a few parking spaces away as far as GPS can tell.
    later = START + timedelta(hours=1)
    await post(hass, client, a_drive("back", start=later, **starts((SHOP[0] + 0.0003, SHOP[1])), **ends(LAKE)))
    await settle(hass)
    assert server == [SHOP, LAKE]
    assert await titles(hass, page, entry) == [
        "Main Street, Springfield → Lake County", "Truck home → Main Street, Springfield",
    ]

    await hass.config_entries.async_reload(entry.entry_id)     # as a restart, from what was saved
    await settle(hass)
    assert server == [SHOP, LAKE]
    assert (await titles(hass, page, entry))[0] == "Main Street, Springfield → Lake County"


async def test_a_place_without_a_name_is_not_asked_about_again(
    hass, setup_entry, hass_ws_client, hass_client, hass_client_no_auth, server
):
    entry = await setup_entry(ON)
    page = await hass_ws_client(hass)
    client = await hass_client_no_auth()
    at_sea = (40.8, -70.0)
    await post(hass, client, a_drive(**ends(at_sea)))
    await post(hass, client, a_drive("drive-2", start=START + timedelta(hours=1), **ends(at_sea)))
    await settle(hass)
    assert server == [at_sea]
    assert await titles(hass, page, entry) == ["Drive from Truck home", "Drive from Truck home"]
    assert (await events(hass, hass_client, entry))[0]["location"] == "40.8, -70.0"


async def test_earlier_drives_get_names_too_newest_first_and_keep_them_when_it_is_turned_off(
    hass, setup_entry, hass_ws_client, hass_client_no_auth, server
):
    entry = await setup_entry()
    page = await hass_ws_client(hass)
    client = await hass_client_no_auth()
    await post(hass, client, a_drive("older", **ends(LAKE)))
    await post(hass, client, a_drive("newer", start=START + timedelta(hours=1), **ends(SHOP)))

    hass.config_entries.async_update_entry(entry, options=ON)
    await settle(hass)
    assert server == [SHOP, LAKE]

    hass.config_entries.async_update_entry(entry, options={})
    await settle(hass)
    await post(hass, client, a_drive("last", start=START + timedelta(hours=2), **ends((40.9, -75.9))))
    await settle(hass)
    assert server == [SHOP, LAKE]
    assert await titles(hass, page, entry) == [
        "Drive from Truck home", "Truck home → Main Street, Springfield", "Truck home → Lake County",
    ]


@pytest.mark.parametrize(("answer", "error"), [
    ({"status": 429}, "the server answered HTTP 429"),
    ({"exc": ClientConnectionError("https://example.test/reverse?lat=40.4000&lon=-75.4000")}, "ClientConnectionError"),
    ({"exc": TimeoutError()}, "TimeoutError"),
    ({"text": "<html>"}, "JSONDecodeError"),
    ({"json": {"error": "Something else"}}, "the answer is not from a Nominatim server"),
    ({"json": []}, "the answer is not from a Nominatim server"),
])
async def test_after_an_error_it_waits_for_the_next_drive(
    hass, setup_entry, hass_client_no_auth, aioclient_mock, caplog, answer, error
):
    aioclient_mock.get(f"{DEFAULT_PLACES_SERVER}/reverse", **answer)
    entry = await setup_entry(ON)
    client = await hass_client_no_auth()
    await post(hass, client, a_drive(**starts(LAKE), **ends(SHOP)))
    await settle(hass)
    assert aioclient_mock.call_count == 1                      # not one for each place
    assert entry.runtime_data.place_lookup.last_error == error
    ours = [record.getMessage() for record in caplog.records if record.name.startswith("custom_components.")]
    assert any(error in message for message in ours)
    assert not any("40.4" in message for message in ours)      # the log doesn't say where the car was

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{DEFAULT_PLACES_SERVER}/reverse", json=ADDRESSES[SHOP])
    await post(hass, client, a_drive("drive-2", start=START + timedelta(hours=1)))
    await settle(hass)
    assert set(entry.runtime_data.places) == {"40.4000,-75.4000", "40.6000,-75.6000", "40.2000,-75.2000"}
    assert entry.runtime_data.place_lookup.last_error is None


async def test_positions_that_are_not_on_earth_are_not_sent(hass, setup_entry, hass_client_no_auth, server):
    await setup_entry(ON)
    client = await hass_client_no_auth()
    await post(hass, client, a_drive(**starts((95.0, 10.0)), **ends((10.0, 181.0))))
    await settle(hass)
    assert server == []


async def test_all_lookups_share_one_queue_with_a_pause(hass, aioclient_mock, monkeypatch):
    monkeypatch.setattr(places, "SECONDS_BETWEEN_REQUESTS", 0.2)
    active, times = 0, []

    async def answer(method, url, _data):
        nonlocal active
        active += 1
        assert active == 1
        times.append(time.monotonic())
        await asyncio.sleep(0.05)
        active -= 1
        return AiohttpClientMockResponse(method, url, json=ADDRESSES[SHOP])

    aioclient_mock.get(f"{DEFAULT_PLACES_SERVER}/reverse", side_effect=answer)
    lookups = [PlaceLookup(hass, DEFAULT_PLACES_SERVER) for _ in range(3)]    # one for each config entry
    await asyncio.gather(*(lookup.async_name(SHOP) for lookup in lookups))
    gaps = [later - earlier for earlier, later in zip(times, times[1:], strict=False)]
    assert len(gaps) == 2
    assert min(gaps) >= 0.24


async def test_another_server_can_be_used(hass, setup_entry, hass_client_no_auth, aioclient_mock):
    aioclient_mock.get("http://nominatim.local:8080/reverse", json=ADDRESSES[SHOP])
    entry = await setup_entry({**ON, CONF_PLACES_SERVER: "http://nominatim.local:8080/"})
    await post(hass, await hass_client_no_auth(), a_drive(**ends(SHOP)))
    await settle(hass)
    assert entry.runtime_data.places == {"40.4000,-75.4000": "Main Street, Springfield"}


async def test_diagnostics_show_neither_the_places_nor_the_server(hass, setup_entry, hass_client_no_auth, server):
    entry = await setup_entry({**ON, CONF_PLACES_SERVER: DEFAULT_PLACES_SERVER})
    await post(hass, await hass_client_no_auth(), a_drive(**ends(SHOP)))
    await settle(hass)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["places_saved"] == 1
    assert diagnostics["place_lookup"] == {"last_error": None}
    for secret in ("Main Street", "Springfield", "40.4", DEFAULT_PLACES_SERVER):
        assert secret not in str(diagnostics)


@pytest.mark.parametrize(("address", "name"), [
    ({"road": "Otsego Court", "town": "Village of Cooperstown", "municipality": "Town of Otsego"},
     "Otsego Court, Village of Cooperstown"),
    ({"road": "Mall Boulevard", "hamlet": "Lafayette Park", "city": "Upper Merion Township"},
     "Mall Boulevard, Upper Merion Township"),
    ({"road": "Hoover Dam Access Road", "county": "Clark County", "state": "Nevada"},
     "Hoover Dam Access Road, Clark County"),
    ({"county": "Deuel County", "state": "Nebraska"}, "Deuel County"),
    ({"country": "United States"}, ""),
])
def test_place_name(address, name):
    assert place_name(address) == name
