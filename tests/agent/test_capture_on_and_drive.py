"""Replays moments from two more captures on the real truck.

2026-12-18, 2023 F-150 Lightning Standard Range, unplugged at 76%:
truck on and parked with the cabin heater running, then the first 90 seconds
of a drive. Payloads come from the raw logs tools/discover.py wrote. The
AutoPi was still polling, and its replies on the bus are the second source.
"""
import pytest
from comma_telemetry_agent.census import parse_uds
from comma_telemetry_agent.derive import EvDeriver
from comma_telemetry_agent.profile import load_profile
from comma_telemetry_agent.signals import SignalStore

from .helpers import LIGHTNING

# Truck on, parked, 112 s into the capture. The heater had just switched off.
PARKED = {
    0x05A: "0000000bebf11000",
    0x07A: "000002c4bc700000",
    0x07B: "8005cb1000000000",
    0x167: "b27fff11ffe00000",
    0x178: "023602004e23c9ff",
    0x242: "ffff2003d7000301",
    0x24B: "02d709821f0a60be",
    0x24C: "4ba0851bec009900",
    0x2EC: "0000000001620001",
    0x312: "0ee034b400000000",
    0x352: "aa0bd308590d5e98",
    0x35E: "00c0006e9ac13800",
    0x367: "07fe07fe102e0000",
    0x3B3: "4488c00c10000002",
    0x3B5: "01220124012c012b",
    0x415: "0000fced08000800",
    0x41A: "6100000000008000",
    0x42D: "0001b82837000000",
    0x430: "0101147708007401",
    0x43C: "32065d3624eaa8c8",
    0x440: "074e2039c0108aa2",
    0x441: "27103a4a58dff04a",
    0x442: "4e206492d0000040",
    0x444: "fe38393d843d9400",
    0x449: "fffcfffcffeffe00",
    0x458: "000002586080907a",
    0x478: "fffe230006005e04",
}
# What the AutoPi was told within two seconds of that moment.
PARKED_REPLIES = {
    0x7E8: ["056215050000cccc", "0462058000cccccc"],
    0x7EE: ["04621e1246cccccc", "0562481f0012cccc", "056248240022cccc"],
    0x768: ["0462dd0530cccccc"],
}

# 79.85 s into the drive capture, accelerating hard through 72 km/h.
DRIVING = {
    0x05A: "00000045f4011300",
    0x07A: "000002acbc700000",
    0x07B: "88244ab000000000",
    0x167: "b282ac119be00000",
    0x178: "01cf02004e15ca01",
    0x242: "ffff1febce000301",
    0x24B: "02d709821f0a60be",
    0x24C: "4ba0851bcf009800",
    0x2EC: "0000000001560001",
    0x312: "0ece24ac03e80000",
    0x352: "c80de42ffe2f6f20",
    0x35E: "00c00059a3a43000",
    0x367: "07fe07fe11190000",
    0x3B3: "4488c00c10000002",
    0x3B5: "01220126012c0126",
    0x415: "1c69f06b08066806",
    0x41A: "5e00000000008000",
    0x42D: "0001b86637000000",
    0x430: "0101147708006401",
    0x43C: "32055d3624eaa8c8",
    0x440: "024e2039d8108aa2",
    0x441: "30183b5b55a4a05b",
    0x442: "4e206432b0000040",
    0x444: "fe38393b703c1c00",
    0x449: "fffcfffcffeffe00",
    0x458: "200002580080907a",
    0x478: "0722330000005e04",
}
DRIVING_REPLIES = {
    0x7E8: ["056215052411cccc"],     # 40 ms before the frames above
    0x7EE: ["04621e1228cccccc"],
}


def replay(payloads):
    profile = load_profile(LIGHTNING)
    store = SignalStore(profile)
    for address, payload in payloads.items():
        store.ingest(address, bytes.fromhex(payload), now=1.0)
    fields = store.fresh(now=1.5)
    EvDeriver(profile.ev).apply(fields)
    return fields


def polled(replies):
    """(module address, identifier) -> integer value of each AutoPi reply."""
    out = {}
    for address, frames in replies.items():
        for frame in frames:
            kind, identifier, value, _truncated = parse_uds(bytes.fromhex(frame))
            assert kind == "reply"
            out[(address, identifier)] = int.from_bytes(value, "big")
    return out


@pytest.fixture(scope="module")
def parked():
    return replay(PARKED)


@pytest.fixture(scope="module")
def driving():
    return replay(DRIVING)


def test_every_profile_message_is_on_the_bus_with_the_truck_on():
    profile = load_profile(LIGHTNING)
    assert set(profile.dbc.by_address) == set(PARKED) == set(DRIVING)


def test_unplugged_and_parked_is_not_charging(parked):
    assert parked["vehicle.ignition"] == "run"
    assert parked["vehicle.gear"] == "park"
    assert parked["charging.plugged_in"] is False
    assert parked["charging.active"] is False
    assert parked["charging.dc_fast"] is False
    assert parked["charging.display_status"] == "not_ready"
    assert parked["charging.status_code"] == 0
    assert parked["charging.target_soc"] == 85


def test_charge_time_estimate_is_dropped_when_unplugged(parked, driving):
    # The truck sent 46 minutes while parked and 281 while driving.
    assert "charging.time_to_full" not in parked
    assert "charging.time_to_full" not in driving


def test_dc_limit_placeholder_is_dropped(parked, driving):
    profile = load_profile(LIGHTNING)
    limit = profile.dbc.by_name["DC_Charge_Limits_FD1"].signals["DcChrgMax_I_Rq"]
    assert limit.decode(bytes.fromhex(PARKED[0x449])) == pytest.approx(1638.3)
    assert "charging.dc_current_limit" not in parked
    assert "charging.dc_current_limit" not in driving


def test_cabin_temperature_is_live_with_the_truck_on(parked, driving):
    assert parked["vehicle.cabin_temp"] == 20.0
    assert driving["vehicle.cabin_temp"] == 24.5


def test_parked_values(parked):
    assert parked["hv_battery.soc_displayed"] == 76.5
    assert parked["hv_battery.voltage"] == 354.0
    assert parked["hv_battery.power"] == pytest.approx(0.39, abs=0.01)
    assert parked["vehicle.range_estimated"] == pytest.approx(240.8)
    assert parked["lv_battery.voltage"] == pytest.approx(13.44, abs=0.01)
    assert parked["vehicle.speed"] == 0


def test_parked_values_agree_with_the_autopi(parked):
    replies = polled(PARKED_REPLIES)
    assert replies[(0x7EE, 0x481F)] == parked["motor.coil_temp"] == 18
    assert replies[(0x7EE, 0x4824)] == parked["motor.inverter_temp"] == 34
    # Outside temperature: one byte, minus 40. The polled value has 1 degC steps.
    assert parked["vehicle.outside_temp"] == pytest.approx(replies[(0x768, 0xDD05)] - 40, abs=1.0)
    assert replies[(0x7E8, 0x1505)] == 0
    assert replies[(0x7E8, 0x0580)] == parked["grille.shutter_position"] == 0
    assert replies[(0x7EE, 0x1E12)] == 0x46        # the AutoPi script's value for park


def test_driving_values(driving):
    assert driving["vehicle.gear"] == "drive"
    assert driving["charging.active"] is False
    assert driving["charging.target_soc"] == 100          # changed from 85 after leaving home
    assert driving["hv_battery.current"] == pytest.approx(416.8)
    assert driving["hv_battery.power"] == pytest.approx(142.5, abs=0.1)
    assert driving["motor.inverter_temp"] == 51


def test_driving_speed_and_gear_agree_with_the_autopi(driving):
    replies = polled(DRIVING_REPLIES)
    # PID 1505 counts 1/128 km/h. The truck was gaining about 8 km/h a second.
    assert replies[(0x7E8, 0x1505)] / 128 == pytest.approx(72.13, abs=0.01)
    assert driving["vehicle.speed"] == pytest.approx(replies[(0x7E8, 0x1505)] / 128, abs=1.0)
    assert replies[(0x7EE, 0x1E12)] == 0x28        # drive
