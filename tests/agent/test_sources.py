from types import SimpleNamespace as NS

import pytest
from comma_telemetry_agent import sources

from .helpers import load_catalog


def test_car_state_fields():
    cs = NS(vEgo=25.0, gearShifter="drive", doorOpen=False, seatbeltUnlatched=False,
            cruiseState=NS(enabled=True, speed=30.0), steeringPressed=True)
    fields = sources.car_state_fields(cs)
    assert fields["vehicle.speed"] == pytest.approx(90.0)
    assert fields["vehicle.gear"] == "drive"
    assert fields["vehicle.cruise_set_speed"] == pytest.approx(108.0)
    assert sources.car_state_internal(cs) == {"steering_pressed": True}


def test_cruise_set_speed_only_when_enabled():
    cs = NS(vEgo=0.0, gearShifter="park", doorOpen=True, seatbeltUnlatched=True,
            cruiseState=NS(enabled=False, speed=30.0))
    fields = sources.car_state_fields(cs)
    assert "vehicle.cruise_set_speed" not in fields
    assert fields["vehicle.door_open"] is True


def test_missing_attributes_cost_a_field_not_a_crash():
    assert sources.car_state_fields(NS(vEgo=1.0)) == {"vehicle.speed": pytest.approx(3.6)}
    assert sources.selfdrive_fields(NS()) == {}
    assert sources.device_fields(NS()) == {}


def test_selfdrive_fields():
    fields = sources.selfdrive_fields(NS(enabled=True, state="enabled", experimentalMode=False),
                                      NS(latActive=True, longActive=False))
    assert fields == {"openpilot.engaged": True, "openpilot.state": "enabled",
                      "openpilot.experimental_mode": False, "openpilot.lat_active": True,
                      "openpilot.long_active": False}


def test_device_fields():
    ds = NS(started=True, cpuTempC=[50.0, 62.5, 58.0], cpuUsagePercent=[10, 30], maxTempC=63.0,
            memoryUsagePercent=41, freeSpacePercent=77.5, powerDrawW=6.2, fanSpeedPercentDesired=30,
            thermalStatus="ok", networkType="cell4G", networkStrength="good", networkMetered=True,
            deviceType="mici")
    fields = sources.device_fields(ds)
    assert fields["openpilot.onroad"] is True
    assert fields["device.cpu_temp"] == 62.5
    assert fields["device.cpu_usage"] == 20
    assert fields["device.network_type"] == "cell4G"
    assert sources.device_type(ds) == "mici"


def test_peripheral_voltage_is_in_volts():
    assert sources.peripheral_fields(NS(voltage=12650)) == {"device.input_voltage": 12.65}
    assert sources.peripheral_fields(NS(voltage=0)) == {}


def test_gps_needs_a_fix():
    fix = NS(hasFix=True, flags=0, latitude=40.0, longitude=-75.0, altitude=30.0, bearingDeg=90.0,
             speed=10.0, horizontalAccuracy=3.0)
    fields = sources.gps_fields(fix)
    assert fields["location.latitude"] == 40.0
    assert fields["location.speed"] == pytest.approx(36.0)
    assert sources.gps_fields(NS(hasFix=False, flags=0, latitude=40.0, longitude=-75.0)) == {}
    assert sources.gps_fields(NS(hasFix=True, flags=0, latitude=0.0, longitude=0.0)) == {}
    # Older schemas signal a fix through flags.
    assert "location.latitude" in sources.gps_fields(NS(flags=1, latitude=40.0, longitude=-75.0))


def test_fork_stats():
    state = {"version": 1, "counters": {"drives": 12, "meters": 34500.0, "seconds": 7200,
                                        "total_lateral_seconds": 3600, "total_longitudinal_seconds": 0}}
    fields = sources.fork_stats_fields(state)
    assert fields == {"fork.drives": 12, "fork.distance": 34.5, "fork.drive_time": 2.0,
                      "fork.lateral_time": 1.0, "fork.longitudinal_time": 0.0}
    assert sources.fork_stats_fields('{"counters": {"drives": 3}}') == {"fork.drives": 3}
    assert sources.fork_stats_fields(None) == {}
    assert sources.fork_stats_fields("not json") == {}


def test_every_generic_field_is_in_the_catalog():
    catalog = load_catalog().FIELDS
    produced = set()
    produced |= set(sources.car_state_fields(NS(vEgo=1.0, gearShifter="park", doorOpen=False, seatbeltUnlatched=False,
                                                cruiseState=NS(enabled=True, speed=1.0))))
    produced |= set(sources.selfdrive_fields(NS(enabled=True, state="enabled", experimentalMode=False),
                                             NS(latActive=True, longActive=True)))
    produced |= set(sources.device_fields(NS(started=True, cpuTempC=[1.0], cpuUsagePercent=[1], maxTempC=1.0,
                                             memoryUsagePercent=1, freeSpacePercent=1.0, powerDrawW=1.0,
                                             fanSpeedPercentDesired=1, thermalStatus="ok", networkType="wifi",
                                             networkStrength="good", networkMetered=False)))
    produced |= set(sources.peripheral_fields(NS(voltage=12000)))
    produced |= set(sources.gps_fields(NS(hasFix=True, latitude=1.0, longitude=1.0, altitude=1.0, bearingDeg=1.0,
                                          speed=1.0, horizontalAccuracy=1.0)))
    produced |= set(sources.fork_stats_fields({"counters": {"drives": 1, "meters": 1, "seconds": 1,
                                                            "total_lateral_seconds": 1,
                                                            "total_longitudinal_seconds": 1}}))
    produced |= {"hv_battery.power", "charging.active", "charging.dc_fast"}   # derive.py
    assert produced <= set(catalog), sorted(produced - set(catalog))
