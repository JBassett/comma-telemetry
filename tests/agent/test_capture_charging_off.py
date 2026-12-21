"""Replays the first capture from a real truck through the profile.

2026-12-18, 2023 F-150 Lightning Standard Range, truck off, AC charging at
about 10 kW. The payloads are the last frame of each message in the report
that tools/discover.py wrote, so this checks the DBC and the profile against
what the truck really sent.
"""
import pytest
from comma_telemetry_agent.census import Census
from comma_telemetry_agent.derive import EvDeriver
from comma_telemetry_agent.profile import load_profile
from comma_telemetry_agent.signals import SignalStore

from .helpers import LIGHTNING

# address -> payload. DC_Charge_Limits_FD1 (0x449) was not on the bus.
CAPTURE = {
    0x05A: "0000000bf5511000",
    0x07A: "000002a7bc700000",
    0x07B: "7f6cca9c00000000",
    0x167: "03800011ffe00000",
    0x178: "010802004e10c9ff",
    0x242: "ffff2009f0000300",
    0x24B: "02c10f438f024cbe",
    0x24C: "4ba07a159e007203",
    0x2EC: "000810cf0155612e",
    0x312: "0a3e63119fd40025",
    0x352: "aa0b5e19fe275af0",
    0x35E: "00c0000072000000",
    0x367: "07fe07fe10940000",
    0x3B3: "10800000e6000000",
    0x3B5: "012f013101300130",
    0x415: "0000c8fa0ffeeffe",
    0x41A: "fe00000000008000",
    0x42D: "0011b82837000000",
    0x430: "0001147708007401",
    0x43C: "32255b3124d98814",
    0x440: "744e203730108aa2",
    0x441: "2710413c551ff03c",
    0x442: "4e20386c46000040",
    0x444: "fe33343aec3b1000",
    0x458: "30000240a17f107a",
    0x478: "fffe290006808304",
}

# The AutoPi was still polling. Three of its answers crossed this bus:
# speed from 0x7E8, gear from 0x7EE and outside temperature from 0x768.
AUTOPI_REPLIES = {
    0x7E8: "0562150500000000",
    0x7EE: "04621e1246000000",
    0x768: "0462dd052b000000",
}


@pytest.fixture(scope="module")
def profile():
    return load_profile(LIGHTNING)


@pytest.fixture
def fields(profile):
    store = SignalStore(profile)
    for address, payload in CAPTURE.items():
        store.ingest(address, bytes.fromhex(payload), now=1.0)
    result = store.fresh(now=1.5)
    EvDeriver(profile.ev).apply(result)
    return result


def test_every_profile_message_but_the_dc_one_was_on_the_bus(profile):
    missing = set(profile.dbc.by_address) - set(CAPTURE)
    assert missing == {profile.dbc.by_name["DC_Charge_Limits_FD1"].address}


def test_ac_charging_is_recognised_with_the_truck_off(fields):
    assert fields["vehicle.gear"] == "park"
    assert fields["charging.active"] is True
    assert fields["charging.dc_fast"] is False
    assert "charging.dc_current_limit" not in fields
    assert fields["charging.status_code"] == 3


def test_the_truck_reports_its_own_charge_state(fields):
    assert fields["charging.display_status"] == "charging_ac"
    assert fields["charging.plugged_in"] is True
    assert fields["charging.target_soc"] == 85


def test_time_to_full_agrees_with_the_energy_still_to_add(fields):
    assert fields["charging.time_to_full"] == 148
    full_pack_kwh = fields["hv_battery.energy_remaining"] / (fields["hv_battery.soc_displayed"] / 100)
    to_add_kwh = full_pack_kwh * (fields["charging.target_soc"] - fields["hv_battery.soc_displayed"]) / 100
    hours = to_add_kwh / -fields["hv_battery.power"]
    assert hours * 60 == pytest.approx(fields["charging.time_to_full"], rel=0.05)


def test_pack_power_agrees_with_the_charger(fields):
    assert fields["hv_battery.power"] == pytest.approx(-10.02, abs=0.01)
    # The truck reported 10.35 kW available from the charger.
    assert -fields["hv_battery.power"] == pytest.approx(fields["charging.power_available"], rel=0.05)


def test_battery_values(fields):
    assert fields["hv_battery.soc_displayed"] == 57.0
    assert fields["hv_battery.soc"] == pytest.approx(55.34)
    assert fields["hv_battery.voltage"] == 339.5
    assert fields["hv_battery.current"] == pytest.approx(-29.5)
    assert fields["hv_battery.energy_remaining"] == pytest.approx(51.7)
    assert fields["hv_battery.temp"] == fields["hv_battery.cell_temp_min"] == 11.0
    assert fields["hv_battery.cell_temp_max"] == 12.0
    assert fields["hv_battery.coolant_temp"] == 13.5


def test_twelve_volt_battery(fields):
    assert fields["lv_battery.soc"] == 91
    assert fields["lv_battery.voltage"] == 15.0


def test_outside_temperature_comes_from_the_signal_that_works_when_off(profile, fields):
    assert fields["vehicle.outside_temp"] == 4.0
    # Climate_Control_Data_FD1 carried its "no data" marker at the same moment.
    stat = profile.dbc.by_name["Climate_Control_Data_FD1"].signals["Outside_Air_Temp_Stat"]
    assert stat.decode(bytes.fromhex(CAPTURE[0x41A])) == 87.0


def test_cabin_temperature_placeholder_is_not_reported_with_the_truck_off(profile, fields):
    assert fields["vehicle.ignition"] == "off"
    cabin = profile.dbc.by_name["Climate_Cntrl_Data_2_FD1"].signals["CabnAmb_Te_Actl"]
    assert cabin.decode(bytes.fromhex(CAPTURE[0x35E])) == 0.0
    assert "vehicle.cabin_temp" not in fields


def test_range_uses_the_candidate_that_fits_a_standard_range_truck(profile, fields):
    assert fields["vehicle.range_estimated"] == pytest.approx(157.1)
    # The signal the profile used before read 291 km, with a next-use charge level of 85%.
    charge_stat = profile.dbc.by_name["HEV_ChargeStat_FD1"]
    payload = bytes.fromhex(CAPTURE[charge_stat.address])
    assert charge_stat.signals["VehElRngeNut_L_Dsply"].decode(payload) == pytest.approx(291.0)
    assert charge_stat.signals["NxtUsgSocEst_Pc_Dsply"].decode(payload) == 85.0


def test_the_stuck_current_signal_is_not_used(profile, fields):
    stuck = profile.dbc.by_name["Battery_Traction_1_FD1"].signals["BattTrac_I_Actl"]
    assert stuck.decode(bytes.fromhex(CAPTURE[0x07A])) == -750.0
    assert fields["hv_battery.current"] != -750.0


def test_tires_and_odometer(fields):
    assert [fields[f"tires.{corner}_pressure"] for corner in ("fl", "fr", "rl", "rr")] == [303, 305, 304, 304]
    assert fields["vehicle.odometer"] == 70775


def test_motor_temperatures(fields):
    assert fields["motor.coil_temp"] == 25
    assert fields["motor.inverter_temp"] == 20


def test_autopi_replies_on_the_bus_agree_with_the_passive_signals(profile, fields):
    census = Census(profile.dbc, bus=0, profile=profile)
    for address, payload in AUTOPI_REPLIES.items():
        census.add(0, address, bytes.fromhex(payload), now=1.0)
    replies = {(d["hex"], d["identifier"]): d["last_value"] for d in census.report()["diagnostics"]}

    # Outside temperature, PID DD05: one byte, minus 40. 3 degC against 4.0 degC passively.
    polled_outside = int(replies[("0x768", "0xDD05")], 16) - 40
    assert polled_outside == 3
    assert fields["vehicle.outside_temp"] == pytest.approx(polled_outside, abs=1.0)

    # Speed, PID 1505: zero both ways.
    assert int(replies[("0x7E8", "0x1505")], 16) == 0
    assert fields["vehicle.speed"] == 0

    # Gear, PID 1E12: 0x46 is the value the AutoPi script treated as park.
    assert replies[("0x7EE", "0x1E12")] == "46"
    assert fields["vehicle.gear"] == "park"
