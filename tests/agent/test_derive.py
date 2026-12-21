import pytest
from comma_telemetry_agent.derive import EvDeriver


def test_power_is_voltage_times_current():
    fields = {"hv_battery.voltage": 350.0, "hv_battery.current": 100.0, "vehicle.gear": "drive"}
    EvDeriver().apply(fields)
    assert fields["hv_battery.power"] == pytest.approx(35.0)
    assert fields["charging.active"] is False
    assert fields["charging.dc_fast"] is False


def test_parked_with_current_into_the_pack_is_charging():
    fields = {"hv_battery.voltage": 350.0, "hv_battery.current": -30.0, "vehicle.gear": "park"}
    EvDeriver().apply(fields)
    assert fields["charging.active"] is True
    assert fields["charging.dc_fast"] is False  # 10.5 kW is within AC range


def test_regen_while_driving_is_not_charging():
    fields = {"hv_battery.voltage": 350.0, "hv_battery.current": -80.0, "vehicle.gear": "drive"}
    EvDeriver().apply(fields)
    assert fields["charging.active"] is False


def test_dc_fast_latches_through_the_taper():
    deriver = EvDeriver()
    fast = {"hv_battery.voltage": 380.0, "hv_battery.current": -300.0, "vehicle.gear": "park"}
    deriver.apply(fast)
    assert fast["charging.dc_fast"] is True

    taper = {"hv_battery.voltage": 400.0, "hv_battery.current": -20.0, "vehicle.gear": "park"}
    deriver.apply(taper)
    assert taper["charging.dc_fast"] is True  # still the same DC session

    done = {"hv_battery.voltage": 400.0, "hv_battery.current": 0.5, "vehicle.gear": "park"}
    deriver.apply(done)
    assert done["charging.active"] is False and done["charging.dc_fast"] is False

    ac = {"hv_battery.voltage": 350.0, "hv_battery.current": -30.0, "vehicle.gear": "park"}
    deriver.apply(ac)
    assert ac["charging.dc_fast"] is False


def test_dc_current_limit_marks_dc_fast():
    fields = {"hv_battery.voltage": 350.0, "hv_battery.current": -20.0, "vehicle.gear": "park",
              "charging.dc_current_limit": 125.0}
    EvDeriver().apply(fields)
    assert fields["charging.dc_fast"] is True


def test_speed_stands_in_for_gear():
    fields = {"hv_battery.current": -30.0, "vehicle.speed": 0.0}
    EvDeriver().apply(fields)
    assert fields["charging.active"] is True
    assert "hv_battery.power" not in fields


def test_no_claims_without_inputs():
    fields = {"vehicle.gear": "park"}
    EvDeriver().apply(fields)
    assert fields == {"vehicle.gear": "park"}

    fields = {"hv_battery.current": -30.0}
    EvDeriver().apply(fields)
    assert "charging.active" not in fields


def test_charge_time_estimate_is_kept_only_for_a_charge_under_way():
    def after(**extra):
        fields = {"charging.time_to_full": 46.0, **extra}
        EvDeriver().apply(fields)
        return "charging.time_to_full" in fields

    assert after(**{"charging.plugged_in": True})
    assert not after(**{"charging.plugged_in": False})
    # No plug signal in the profile: fall back on the derived charging state.
    charging = {"hv_battery.voltage": 340.0, "hv_battery.current": -29.5, "vehicle.gear": "park"}
    assert after(**charging)
    assert not after(**{**charging, "hv_battery.current": 1.2})
    # Nothing to go on.
    assert not after()
    # Plugged in but not drawing current yet (scheduled, paused): the estimate still means something.
    assert after(**{"charging.plugged_in": True, **charging, "hv_battery.current": 0.0})
