import json
from urllib.parse import parse_qs

from custom_components.comma_telemetry.abrp import ABRP_URL, build_tlm
from custom_components.comma_telemetry.const import (
    CONF_ABRP_API_KEY,
    CONF_ABRP_CAR_MODEL,
    CONF_ABRP_ENABLED,
    CONF_ABRP_INTERVAL,
    CONF_ABRP_TOKEN,
)

from .conftest import WEBHOOK_ID, telemetry

URL = f"/api/webhook/{WEBHOOK_ID}"
OPTIONS = {CONF_ABRP_ENABLED: True, CONF_ABRP_TOKEN: "user-token", CONF_ABRP_API_KEY: "api-key",
           CONF_ABRP_CAR_MODEL: "ford:f150:23", CONF_ABRP_INTERVAL: 5}

DRIVING = {
    "hv_battery.soc_displayed": 71.5, "hv_battery.soc": 68.2, "hv_battery.power": 21.573,
    "hv_battery.voltage": 352.5, "hv_battery.current": 61.2, "hv_battery.energy_remaining": 68.35,
    "hv_battery.cell_temp_min": 20, "hv_battery.cell_temp_max": 23,
    "vehicle.speed": 88.44, "vehicle.gear": "drive", "vehicle.outside_temp": 4.5, "vehicle.odometer": 20123,
    "charging.active": False, "charging.dc_fast": False,
    "tires.fl_pressure": 290, "location.latitude": 40.1234567, "location.longitude": -75.7654321,
    "location.altitude": 31.4, "location.heading": 181.2,
}


def test_build_tlm_maps_fields_to_abrp_names():
    tlm = build_tlm(DRIVING, "ford:f150:23", 1_800_000_000)
    assert tlm == {
        "utc": 1_800_000_000, "soc": 71.5, "power": 21.57, "speed": 88.4, "lat": 40.123457, "lon": -75.765432,
        "elevation": 31, "heading": 181, "voltage": 352.5, "current": 61.2, "soe": 68.35, "ext_temp": 4.5,
        "odometer": 20123, "tire_pressure_fl": 290, "batt_temp": 21.5, "is_charging": 0, "is_parked": 0,
        "car_model": "ford:f150:23",
    }


def test_build_tlm_charging_and_fallbacks():
    tlm = build_tlm({"hv_battery.soc": 55.04, "charging.active": True, "charging.dc_fast": True,
                     "vehicle.gear": "park", "hv_battery.temp": 30.26}, None, 1)
    assert tlm == {"utc": 1, "soc": 55.0, "batt_temp": 30.3, "is_charging": 1, "is_dcfc": 1, "is_parked": 1}


def test_build_tlm_needs_a_state_of_charge():
    assert build_tlm({"vehicle.speed": 10.0}, None, 1) is None


async def test_telemetry_is_forwarded_to_abrp(hass, setup_entry, hass_client_no_auth, aioclient_mock):
    aioclient_mock.post(ABRP_URL, json={"status": "ok"})
    entry = await setup_entry(OPTIONS)
    client = await hass_client_no_auth()

    await client.post(URL, json=telemetry(DRIVING))
    await hass.async_block_till_done(wait_background_tasks=True)

    assert aioclient_mock.call_count == 1
    _method, _url, data, headers = aioclient_mock.mock_calls[0]
    assert headers["Authorization"] == "APIKEY api-key"
    form = data if isinstance(data, dict) else {k: v[0] for k, v in parse_qs(data).items()}
    assert form["token"] == "user-token"
    tlm = json.loads(form["tlm"])
    assert tlm["soc"] == 71.5 and tlm["car_model"] == "ford:f150:23" and tlm["is_parked"] == 0
    assert entry.runtime_data.abrp.sent == 1

    # A second message inside the interval is not forwarded.
    await client.post(URL, json=telemetry(DRIVING))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == 1


async def test_messages_without_soc_are_not_forwarded(hass, setup_entry, hass_client_no_auth, aioclient_mock):
    aioclient_mock.post(ABRP_URL, json={"status": "ok"})
    await setup_entry(OPTIONS)
    client = await hass_client_no_auth()
    await client.post(URL, json=telemetry({"device.cpu_temp": 50.0}))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == 0


async def test_abrp_rejection_is_recorded(hass, setup_entry, hass_client_no_auth, aioclient_mock):
    aioclient_mock.post(ABRP_URL, json={"status": "error", "errors": "bad token"})
    entry = await setup_entry(OPTIONS)
    client = await hass_client_no_auth()
    await client.post(URL, json=telemetry(DRIVING))
    await hass.async_block_till_done(wait_background_tasks=True)
    exporter = entry.runtime_data.abrp
    assert exporter.sent == 0 and "bad token" in exporter.last_error


async def test_abrp_is_off_without_options(hass, setup_entry, hass_client_no_auth, aioclient_mock):
    entry = await setup_entry()
    assert entry.runtime_data.abrp is None
    client = await hass_client_no_auth()
    await client.post(URL, json=telemetry(DRIVING))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == 0
