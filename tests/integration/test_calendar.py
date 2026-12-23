import asyncio
from datetime import datetime, timedelta

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from custom_components.comma_telemetry.const import DOMAIN
from custom_components.comma_telemetry.diagnostics import async_get_config_entry_diagnostics

from .conftest import WEBHOOK_ID, drive_summary

URL = f"/api/webhook/{WEBHOOK_ID}"

START = datetime(2026, 12, 22, 20, 39, 52, tzinfo=dt_util.UTC)
HOME = {"latitude": 40.0, "longitude": -75.0}
WORK = {"latitude": 40.2, "longitude": -75.2}
MAPS = "https://www.google.com/maps"
START_LINK = f"Start: {MAPS}/search/?api=1&query=40.00000%2C-75.00000"
END_LINK = f"End: {MAPS}/search/?api=1&query=40.20000%2C-75.20000"
DIRECTIONS_LINK = (f"Directions: {MAPS}/dir/?api=1&origin=40.00000%2C-75.00000"
                   "&destination=40.20000%2C-75.20000&travelmode=driving")


@pytest.fixture(autouse=True)
async def zones(hass):
    zone = {"radius": 100}
    assert await async_setup_component(hass, "zone", {"zone": [
        {"name": "Truck home", **HOME, **zone}, {"name": "Work", **WORK, **zone},
    ]})
    await hass.async_block_till_done()


def a_drive(drive_id="drive-1", start=START, minutes=30, **overrides):
    positions = {
        "start_latitude": HOME["latitude"], "start_longitude": HOME["longitude"],
        "end_latitude": WORK["latitude"], "end_longitude": WORK["longitude"],
    }
    end = start + timedelta(minutes=minutes)
    times = {"start_ts": start.timestamp(), "end_ts": end.timestamp()}
    message = drive_summary(drive_id, **{**positions, **times, **overrides})
    message["drive"] = {key: value for key, value in message["drive"].items() if value is not None}
    return message  # None means the agent left the value out


def calendar_id(hass, entry):
    entity_id = er.async_get(hass).async_get_entity_id("calendar", DOMAIN, f"{entry.entry_id}_drives")
    assert entity_id is not None
    return entity_id


async def events(hass, hass_client, entry, start=START - timedelta(days=1), end=START + timedelta(days=1)):
    """What the calendar page gets."""
    client = await hass_client()
    response = await client.get(f"/api/calendars/{calendar_id(hass, entry)}",
                                params={"start": start.isoformat(), "end": end.isoformat()})
    assert response.status == 200
    return await response.json()


async def post(hass, client, message):
    response = await client.post(URL, json=message)
    await hass.async_block_till_done()
    assert response.status == 200


async def test_a_drive_becomes_an_event(hass, setup_entry, hass_client, hass_client_no_auth):
    entry = await setup_entry()
    assert await events(hass, hass_client, entry) == []

    await post(hass, await hass_client_no_auth(), a_drive())
    (event,) = await events(hass, hass_client, entry)
    assert datetime.fromisoformat(event["start"]["dateTime"]) == START
    assert datetime.fromisoformat(event["end"]["dateTime"]) == START + timedelta(minutes=30)
    assert event["summary"] == "Truck home → Work (30.0 km)"
    assert event["location"] == "Work"
    assert event["uid"] == "drive-1"
    assert event["description"].splitlines() == [
        "Distance: 30.0 km",
        "Duration: 30 min",
        "Speed: 60 km/h average, 110 km/h max",
        "Energy used: 10.0 kWh (3.00 km/kWh)",
        "Battery: 80.0 % → 70.0 %",
        "Engaged: 90 % of the distance",
        "Disengagements: 2",
        "Steering overrides: 4",
        "",
        START_LINK,
        END_LINK,
        DIRECTIONS_LINK,
    ]
    assert hass.states.get(calendar_id(hass, entry)).state == "off"


async def test_an_open_calendar_shows_a_new_drive(hass, setup_entry, hass_ws_client, hass_client_no_auth):
    entry = await setup_entry()
    page = await hass_ws_client(hass)
    await page.send_json_auto_id({
        "type": "calendar/event/subscribe", "entity_id": calendar_id(hass, entry),
        "start": (START - timedelta(days=1)).isoformat(), "end": (START + timedelta(days=1)).isoformat(),
    })
    assert (await page.receive_json())["success"]
    assert (await page.receive_json())["event"]["events"] == []

    await post(hass, await hass_client_no_auth(), a_drive())
    async with asyncio.timeout(5):
        (event,) = (await page.receive_json())["event"]["events"]
    assert event["summary"] == "Truck home → Work (30.0 km)"


async def test_events_use_the_configured_unit_system(hass, setup_entry, hass_client, hass_client_no_auth):
    hass.config.units = US_CUSTOMARY_SYSTEM
    entry = await setup_entry()
    await post(hass, await hass_client_no_auth(), a_drive(minutes=105, duration_s=6300.0))
    (event,) = await events(hass, hass_client, entry)
    assert event["summary"] == "Truck home → Work (18.6 mi)"
    assert event["description"].splitlines()[:4] == [
        "Distance: 18.6 mi",
        "Duration: 1 h 45 min",
        "Speed: 11 mph average, 68 mph max",
        "Energy used: 10.0 kWh (1.86 mi/kWh)",
    ]


@pytest.mark.parametrize(("overrides", "title", "location"), [
    ({"end_latitude": 41.0}, "Drive from Truck home", "41.0, -75.2"),
    ({"start_latitude": 41.0}, "Drive to Work", "Work"),
    ({"start_latitude": 41.0, "end_latitude": 41.0}, "Drive", "41.0, -75.2"),
    # What agents up to 0.2.1 send, and a drive without GPS.
    (dict.fromkeys(("start_latitude", "start_longitude", "end_latitude", "end_longitude")), "Drive", None),
])
async def test_places_that_are_not_known(hass, setup_entry, hass_client, hass_client_no_auth, overrides, title,
                                         location):
    entry = await setup_entry()
    await post(hass, await hass_client_no_auth(), a_drive(**overrides))
    (event,) = await events(hass, hass_client, entry)
    assert event["summary"] == f"{title} (30.0 km)"
    assert event["location"] == location


async def test_a_drive_that_gained_energy_has_no_efficiency(hass, setup_entry, hass_client, hass_client_no_auth):
    entry = await setup_entry()
    await post(hass, await hass_client_no_auth(), a_drive(energy_used_kwh=-3.2))
    (event,) = await events(hass, hass_client, entry)
    assert "Energy gained: 3.2 kWh" in event["description"]
    assert "km/kWh" not in event["description"]


async def test_a_drive_with_only_the_required_values(hass, setup_entry, hass_client, hass_client_no_auth):
    optional = ("max_speed_kph", "energy_used_kwh", "energy_source", "soc_start", "soc_end", "steering_overrides")
    entry = await setup_entry()
    await post(hass, await hass_client_no_auth(), a_drive(**dict.fromkeys(optional)))
    (event,) = await events(hass, hass_client, entry)
    assert event["description"].splitlines() == [
        "Distance: 30.0 km", "Duration: 30 min", "Speed: 60 km/h average", "Engaged: 90 % of the distance",
        "Disengagements: 2", "", START_LINK, END_LINK, DIRECTIONS_LINK,
    ]


@pytest.mark.parametrize(("missing", "links"), [
    ("start", [END_LINK]),
    ("end", [START_LINK]),
    ("both", []),
])
async def test_map_links_need_a_position(hass, setup_entry, hass_client, hass_client_no_auth, missing, links):
    ends = ("start", "end") if missing == "both" else (missing,)
    entry = await setup_entry()
    await post(hass, await hass_client_no_auth(), a_drive(**{f"{end}_latitude": None for end in ends}))
    (event,) = await events(hass, hass_client, entry)
    assert [line for line in event["description"].splitlines() if MAPS in line] == links
    assert event["description"] == event["description"].strip()


async def test_only_drives_in_the_range_are_returned_in_order(hass, setup_entry, hass_client, hass_client_no_auth):
    entry = await setup_entry()
    client = await hass_client_no_auth()
    # A summary can wait on the comma, so drives can arrive out of order.
    for name, hours in (("late", 5), ("early", 1), ("next-day", 30), ("before", -30)):
        await post(hass, client, a_drive(name, start=START + timedelta(hours=hours)))
    found = await events(hass, hass_client, entry, START, START + timedelta(hours=12))
    assert [event["uid"] for event in found] == ["early", "late"]
    # A range that starts during a drive includes it.
    middle = START + timedelta(hours=1, minutes=10)
    found = await events(hass, hass_client, entry, middle, middle + timedelta(minutes=5))
    assert [event["uid"] for event in found] == ["early"]


@pytest.mark.parametrize("times", [
    {"start_ts": None}, {"end_ts": None}, {"start_ts": "yesterday"}, {"end_ts": 1e300}, {"end_ts": 0.0},
])
async def test_a_drive_without_usable_times_does_not_break_the_calendar(hass, setup_entry, hass_client,
                                                                        hass_client_no_auth, times):
    entry = await setup_entry()
    client = await hass_client_no_auth()
    await post(hass, client, a_drive("bad", **times))
    await post(hass, client, a_drive("good"))
    assert [event["uid"] for event in await events(hass, hass_client, entry)] == ["good"]


async def test_drives_are_kept_across_a_restart_and_repeats_are_ignored(hass, setup_entry, hass_client,
                                                                       hass_client_no_auth, hass_storage):
    entry = await setup_entry()
    client = await hass_client_no_auth()
    # More than the 100 IDs the hub remembers to spot repeats.
    for number in range(105):
        assert (await client.post(URL, json=a_drive(f"drive-{number}", start=START + timedelta(minutes=number),
                                                    minutes=1))).status == 200
    await post(hass, client, a_drive("drive-104", start=START + timedelta(minutes=104), minutes=1))
    saved = hass_storage[f"{DOMAIN}.{entry.entry_id}.drives"]["data"]["drives"]
    assert len(saved) == 105                                   # already on disk when the agent gets its reply

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert len(await events(hass, hass_client, entry)) == 105


async def test_the_last_drive_from_an_older_version_is_carried_over(hass, make_entry, hass_client, hass_storage):
    entry = make_entry()
    key = f"{DOMAIN}.{entry.entry_id}"
    drive = a_drive("from-0.2.1")["drive"]
    hass_storage[key] = {"version": 1, "minor_version": 1, "key": key,
                         "data": {"drive_ids": [drive["id"]], "last_drive": drive}}
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert [event["uid"] for event in await events(hass, hass_client, entry)] == ["from-0.2.1"]


async def test_removing_the_integration_deletes_the_drives(hass, setup_entry, hass_client_no_auth, hass_storage):
    entry = await setup_entry()
    await post(hass, await hass_client_no_auth(), a_drive())
    assert f"{DOMAIN}.{entry.entry_id}.drives" in hass_storage
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert not [key for key in hass_storage if key.startswith(DOMAIN)]


async def test_diagnostics_do_not_show_where_a_drive_went(hass, setup_entry, hass_client_no_auth):
    entry = await setup_entry()
    await post(hass, await hass_client_no_auth(), a_drive())
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["drives_saved"] == 1
    assert diagnostics["last_drive"]["distance_km"] == 30.0
    for value in (*HOME.values(), *WORK.values()):
        assert str(value) not in str(diagnostics)
