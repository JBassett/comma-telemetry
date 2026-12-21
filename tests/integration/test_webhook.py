from datetime import timedelta

from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.comma_telemetry.const import DOMAIN, ONLINE_TIMEOUT_S

from .conftest import WEBHOOK_ID, drive_summary, telemetry

URL = f"/api/webhook/{WEBHOOK_ID}"

FIELDS = {
    "hv_battery.soc_displayed": 71.5,
    "hv_battery.power": 21.57,
    "vehicle.speed": 88.4,
    "vehicle.gear": "drive",
    "charging.active": False,
    "openpilot.onroad": True,
    "openpilot.engaged": True,
    "device.cpu_temp": 61.0,
    "tires.fl_pressure": 290,
    "location.latitude": 40.0,
    "location.longitude": -75.0,
    "location.accuracy": 3.0,
    "location.heading": 181.0,
}


def state_of(hass, entry, platform, key):
    entity_id = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{entry.entry_id}_{key}")
    assert entity_id is not None, f"no {platform} entity for {key}"
    return hass.states.get(entity_id)


async def post(hass, client, message):
    response = await client.post(URL, json=message)
    await hass.async_block_till_done()
    return response


async def test_telemetry_creates_entities_on_both_devices(hass, setup_entry, hass_client_no_auth):
    entry = await setup_entry()
    client = await hass_client_no_auth()
    assert state_of(hass, entry, "binary_sensor", "online").state == STATE_OFF

    response = await post(hass, client, telemetry(FIELDS))
    assert response.status == 200

    battery = state_of(hass, entry, "sensor", "hv_battery.soc_displayed")
    assert battery.state == "71.5"
    assert battery.attributes["unit_of_measurement"] == "%"
    assert battery.attributes["device_class"] == "battery"
    assert state_of(hass, entry, "sensor", "vehicle.gear").state == "drive"
    assert state_of(hass, entry, "sensor", "device.cpu_temp").state == "61.0"
    assert state_of(hass, entry, "binary_sensor", "charging.active").state == STATE_OFF
    assert state_of(hass, entry, "binary_sensor", "openpilot.engaged").state == STATE_ON
    assert state_of(hass, entry, "binary_sensor", "online").state == STATE_ON

    tracker = state_of(hass, entry, "device_tracker", "location")
    assert tracker.attributes["latitude"] == 40.0
    assert tracker.attributes["longitude"] == -75.0
    assert tracker.attributes["heading"] == 181.0

    devices = dr.async_get(hass)
    comma = devices.async_get_device_by_identifier((DOMAIN, f"{entry.entry_id}_comma"), entry.entry_id)
    vehicle = devices.async_get_device_by_identifier((DOMAIN, f"{entry.entry_id}_vehicle"), entry.entry_id)
    assert comma.name == "Truck" and comma.model == "comma four"
    assert comma.sw_version == "firestar5683/StarPilot stable 7.0"
    assert vehicle.name == "Ford F-150 Lightning" and vehicle.manufacturer == "Ford"
    assert vehicle.via_device_id == comma.id

    registry = er.async_get(hass)
    battery_entry = registry.async_get(registry.async_get_entity_id("sensor", DOMAIN,
                                                                    f"{entry.entry_id}_hv_battery.soc_displayed"))
    cpu_entry = registry.async_get(registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_device.cpu_temp"))
    assert battery_entry.device_id == vehicle.id
    assert cpu_entry.device_id == comma.id


async def test_vehicle_entities_survive_an_entity_id_rename(hass, setup_entry, hass_client_no_auth):
    # A rename makes Home Assistant remove the entity and add it again. With the
    # deprecated via_device in its device info, that second add failed and the
    # entity was left with no state.
    entry = await setup_entry()
    client = await hass_client_no_auth()
    await post(hass, client, telemetry(FIELDS))
    registry = er.async_get(hass)
    for platform, key, new_id in (("sensor", "vehicle.speed", "sensor.garage_truck_speed"),
                                  ("device_tracker", "location", "device_tracker.garage_truck")):
        old_id = registry.async_get_entity_id(platform, DOMAIN, f"{entry.entry_id}_{key}")
        registry.async_update_entity(old_id, new_entity_id=new_id)
    await hass.async_block_till_done()

    assert hass.states.get("sensor.garage_truck_speed").state == "88.4"
    assert hass.states.get("device_tracker.garage_truck").attributes["latitude"] == 40.0
    await post(hass, client, telemetry({"vehicle.speed": 50.0}))
    assert hass.states.get("sensor.garage_truck_speed").state == "50.0"

    devices = dr.async_get(hass)
    comma = devices.async_get_device_by_identifier((DOMAIN, f"{entry.entry_id}_comma"), entry.entry_id)
    vehicle = devices.async_get_device_by_identifier((DOMAIN, f"{entry.entry_id}_vehicle"), entry.entry_id)
    assert vehicle.via_device_id == comma.id


async def test_values_update_and_missing_fields_keep_their_last_value(hass, setup_entry, hass_client_no_auth):
    entry = await setup_entry()
    client = await hass_client_no_auth()
    await post(hass, client, telemetry(FIELDS))
    await post(hass, client, telemetry({"hv_battery.soc_displayed": 70.0}))
    assert state_of(hass, entry, "sensor", "hv_battery.soc_displayed").state == "70.0"
    assert state_of(hass, entry, "sensor", "vehicle.gear").state == "drive"


async def test_unknown_fields_and_wrong_types_are_ignored(hass, setup_entry, hass_client_no_auth):
    entry = await setup_entry()
    client = await hass_client_no_auth()
    response = await post(hass, client, telemetry({
        "made.up": 1, "hv_battery.soc_displayed": "seventy", "charging.active": 1,
        "vehicle.gear": 3, "vehicle.speed": 50.0,
    }))
    assert response.status == 200
    hub = entry.runtime_data
    assert hub.known_keys == {"vehicle.speed"}
    assert hub.unknown_keys == {"made.up"}
    assert state_of(hass, entry, "sensor", "vehicle.speed").state == "50.0"


async def test_an_unknown_enum_value_reads_as_unknown(hass, setup_entry, hass_client_no_auth):
    entry = await setup_entry()
    client = await hass_client_no_auth()
    await post(hass, client, telemetry({"vehicle.gear": "hyperdrive"}))
    assert state_of(hass, entry, "sensor", "vehicle.gear").state == "unknown"


async def test_bad_requests_are_rejected(hass, setup_entry, hass_client_no_auth):
    await setup_entry()
    client = await hass_client_no_auth()
    assert (await client.post(URL, data="{not json")).status == 400
    assert (await client.post(URL, json={"schema": 2, "type": "telemetry", "fields": {}})).status == 400
    assert (await client.post(URL, json={"schema": 1, "type": "nonsense"})).status == 400
    assert (await client.post(URL, json={"schema": 1, "type": "telemetry"})).status == 400
    assert (await client.post(URL, json={"schema": 1, "type": "drive_summary", "drive": {"id": "x"}})).status == 400
    assert (await client.post(URL, data="x" * 70_000)).status == 413
    assert (await client.get(URL)).status == 405


async def test_online_turns_off_after_silence(hass, setup_entry, hass_client_no_auth):
    entry = await setup_entry()
    client = await hass_client_no_auth()
    await post(hass, client, telemetry({"vehicle.speed": 1.0}))
    assert state_of(hass, entry, "binary_sensor", "online").state == STATE_ON

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=ONLINE_TIMEOUT_S + 5))
    await hass.async_block_till_done()
    assert state_of(hass, entry, "binary_sensor", "online").state == STATE_OFF
    # The last reading stays visible while the car sleeps.
    assert state_of(hass, entry, "sensor", "vehicle.speed").state == "1.0"


async def test_drive_summaries_build_totals_once(hass, setup_entry, hass_client_no_auth):
    entry = await setup_entry()
    client = await hass_client_no_auth()
    assert (await post(hass, client, drive_summary())).status == 200
    assert (await post(hass, client, drive_summary())).status == 200          # a retry of the same drive
    assert (await post(hass, client, drive_summary("2026-12-19T09:00:00Z", distance_km=10.0, engaged_km=5.0,
                                                    energy_used_kwh=-2.0))).status == 200

    assert state_of(hass, entry, "sensor", "lifetime_drives").state == "2.0"
    assert float(state_of(hass, entry, "sensor", "lifetime_distance").state) == 40.0
    assert float(state_of(hass, entry, "sensor", "lifetime_engaged_distance").state) == 32.0
    assert float(state_of(hass, entry, "sensor", "lifetime_energy").state) == 10.0   # negative energy is not added
    assert float(state_of(hass, entry, "sensor", "lifetime_engaged_share").state) == 80.0
    assert float(state_of(hass, entry, "sensor", "last_drive_distance").state) == 10.0
    assert float(state_of(hass, entry, "sensor", "last_drive_engaged_distance").state) == 50.0


async def test_a_second_drive_with_a_used_id_is_ignored_with_a_warning(hass, setup_entry, hass_client_no_auth,
                                                                        caplog):
    # Agent 0.1.0 named drives by their start time on a clock that resets at boot,
    # so a later drive could reuse an ID. A retry of the same drive stays silent.
    entry = await setup_entry()
    client = await hass_client_no_auth()
    await post(hass, client, drive_summary("2026-10-15T15:58:25Z", end_ts=1000.0))
    await post(hass, client, drive_summary("2026-10-15T15:58:25Z", end_ts=1000.0))
    assert "already used by another drive" not in caplog.text

    assert await hass.config_entries.async_reload(entry.entry_id)               # the end times are stored
    await hass.async_block_till_done()
    client = await hass_client_no_auth()
    response = await post(hass, client, drive_summary("2026-10-15T15:58:25Z", end_ts=6000.0))
    assert response.status == 200                                               # the agent must not retry it
    assert "already used by another drive" in caplog.text
    assert state_of(hass, entry, "sensor", "lifetime_drives").state == "1.0"


async def test_efficiency_uses_the_configured_unit_system(hass, setup_entry, hass_client_no_auth):
    from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

    entry = await setup_entry()
    client = await hass_client_no_auth()
    await post(hass, client, drive_summary())                                   # 30 km on 10 kWh
    metric = state_of(hass, entry, "sensor", "last_drive_efficiency")
    assert metric.attributes["unit_of_measurement"] == "km/kWh"
    assert float(metric.state) == 3.0

    hass.config.units = US_CUSTOMARY_SYSTEM
    await post(hass, client, drive_summary("another"))
    imperial = state_of(hass, entry, "sensor", "last_drive_efficiency")
    assert imperial.attributes["unit_of_measurement"] == "mi/kWh"
    assert abs(float(imperial.state) - 1.864) < 0.001


async def test_entities_and_totals_survive_a_reload(hass, setup_entry, hass_client_no_auth):
    entry = await setup_entry()
    client = await hass_client_no_auth()
    await post(hass, client, telemetry(FIELDS))
    await post(hass, client, drive_summary())

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.runtime_data.values == {}                                      # nothing received since the reload
    assert state_of(hass, entry, "sensor", "hv_battery.soc_displayed").state == "71.5"
    assert state_of(hass, entry, "binary_sensor", "openpilot.engaged").state == STATE_ON
    assert state_of(hass, entry, "device_tracker", "location").attributes["latitude"] == 40.0
    assert state_of(hass, entry, "sensor", "lifetime_drives").state == "1.0"

    client = await hass_client_no_auth()
    await post(hass, client, drive_summary())                                   # still recognised as a repeat
    assert state_of(hass, entry, "sensor", "lifetime_drives").state == "1.0"


async def test_unload_removes_the_webhook(hass, setup_entry, hass_client_no_auth):
    entry = await setup_entry()
    client = await hass_client_no_auth()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    response = await client.post(URL, json=telemetry({"vehicle.speed": 1.0}))
    assert response.status == 200          # Home Assistant answers 200 to unknown webhooks by design
    assert hass.states.get("sensor.truck_vehicle_speed") is None
