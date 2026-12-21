"""Fixtures for the Home Assistant integration tests."""
import pytest
from homeassistant.const import CONF_WEBHOOK_ID
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.comma_telemetry.const import DOMAIN

WEBHOOK_ID = "test-webhook-id"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Let Home Assistant load integrations from custom_components/."""
    yield


@pytest.fixture
async def http(hass):
    """The webhook URL builder needs the http component's config."""
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, "http", {})
    await hass.async_block_till_done()


@pytest.fixture
def make_entry(hass):
    def _make(options=None, title="Truck"):
        entry = MockConfigEntry(domain=DOMAIN, title=title, data={CONF_WEBHOOK_ID: WEBHOOK_ID}, options=options or {})
        entry.add_to_hass(hass)
        return entry

    return _make


@pytest.fixture
async def setup_entry(hass, make_entry):
    async def _setup(options=None):
        entry = make_entry(options)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry

    return _setup


def telemetry(fields, device=None, vehicle=None):
    return {
        "schema": 1,
        "type": "telemetry",
        "ts": 1_800_000_000.0,
        "agent": {"version": "0.1.0"},
        "device": device if device is not None else {"id": "abc123", "type": "mici", "fork": "firestar5683/StarPilot",
                                                     "branch": "stable", "version": "7.0"},
        "vehicle": vehicle if vehicle is not None else {"fingerprint": "FORD_F_150_LIGHTNING_MK1", "brand": "ford",
                                                        "name": "Ford F-150 Lightning"},
        "fields": fields,
    }


def drive_summary(drive_id="2026-12-18T21:10:00Z", **overrides):
    drive = {
        "id": drive_id, "start_ts": 1.0, "end_ts": 1801.0, "duration_s": 1800.0, "distance_km": 30.0,
        "engaged_s": 1350.0, "engaged_km": 27.0, "lat_active_s": 1350.0, "long_active_s": 0.0,
        "disengagements": 2, "steering_overrides": 4, "max_speed_kph": 110.0, "energy_used_kwh": 10.0,
        "energy_source": "energy_remaining", "soc_start": 80.0, "soc_end": 70.0,
    }
    drive.update(overrides)
    return {"schema": 1, "type": "drive_summary", "ts": 1_800_000_000.0, "agent": {"version": "0.1.0"},
            "device": {}, "vehicle": {}, "drive": drive}
