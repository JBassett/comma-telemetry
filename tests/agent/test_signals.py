from comma_telemetry_agent.profile import load_profile
from comma_telemetry_agent.signals import SignalStore

from .helpers import LIGHTNING, pack


def make():
    profile = load_profile(LIGHTNING)
    return profile, SignalStore(profile)


def test_decodes_mapped_signals():
    profile, store = make()
    message = profile.dbc.by_name["Battery_Traction_4_FD1"]
    frame = pack(message, {"BattTracSoc_Pc_Dsply": 71.5, "BattTracSoc2_Pc_Actl": 68.25})
    store.ingest(message.address, frame, now=10.0)
    fresh = store.fresh(now=11.0)
    assert fresh["hv_battery.soc_displayed"] == 71.5
    assert abs(fresh["hv_battery.soc"] - 68.25) < 1e-6


def test_stale_values_are_dropped():
    profile, store = make()
    message = profile.dbc.by_name["Battery_Traction_Current_FD1"]
    store.ingest(message.address, pack(message, {"BattTrac2_I_Actl": -42.0}), now=10.0)
    assert store.fresh(now=12.0)["hv_battery.current"] == -42.0
    assert "hv_battery.current" not in store.fresh(now=16.0)  # max_age_s is 5


def test_out_of_range_values_do_not_replace_good_ones():
    profile, store = make()
    message = profile.dbc.by_name["Tire_Pressure_Data_FD1"]
    store.ingest(message.address, pack(message, {"Tire_Press_LF_Data": 290}), now=1.0)
    store.ingest(message.address, pack(message, {"Tire_Press_LF_Data": 65535}), now=2.0)
    assert store.fresh(now=3.0)["tires.fl_pressure"] == 290


def test_value_map_and_unmapped_values():
    profile, store = make()
    message = profile.dbc.by_name["Gear_Shift_by_Wire_FD1"]
    store.ingest(message.address, pack(message, {"TrnRng_D_RqGsm": 3}), now=1.0)
    assert store.fresh(now=1.5)["vehicle.gear"] == "drive"
    store.ingest(message.address, pack(message, {"TrnRng_D_RqGsm": 15}), now=2.0)  # Fault: not mapped
    assert store.fresh(now=2.5)["vehicle.gear"] == "drive"


def test_scale_turns_grille_steps_into_percent():
    profile, store = make()
    message = profile.dbc.by_name["PowertrainData_2"]
    store.ingest(message.address, pack(message, {"GrllShtrPos_D_Cmd": 15}), now=1.0)
    assert abs(store.fresh(now=1.5)["grille.shutter_position"] - 100.0) < 0.01


def test_unknown_address_is_ignored():
    _profile, store = make()
    store.ingest(0x7FF, bytes(8), now=1.0)
    assert store.fresh(now=1.0) == {}


def test_a_conditional_field_needs_its_condition_known_and_met(tmp_path):
    (tmp_path / "x.dbc").write_text(
        'BO_ 1 Temp: 8 X\n SG_ T : 7|8@0+ (1,0) [0|255] "" X\n'
        'BO_ 2 Body: 8 X\n SG_ Ign : 7|8@0+ (1,0) [0|255] "" X\n'
    )
    (tmp_path / "p.toml").write_text(
        'name = "x"\nfingerprints = ["X"]\ndbc = "x.dbc"\n'
        '[signals."vehicle.cabin_temp"]\nmessage = "Temp"\nsignal = "T"\n'
        'when = { field = "vehicle.ignition", in = ["run", "start"] }\n'
        '[signals."vehicle.ignition"]\nmessage = "Body"\nsignal = "Ign"\nmap = { 1 = "off", 4 = "run" }\n'
    )
    store = SignalStore(load_profile(tmp_path / "p.toml"))
    frame = lambda value: bytes([value]) + bytes(7)  # noqa: E731

    store.ingest(1, frame(21), now=0.0)
    assert store.fresh(now=0.1) == {}                                   # ignition not known yet
    store.ingest(2, frame(4), now=0.2)
    assert store.fresh(now=0.3) == {"vehicle.cabin_temp": 21.0, "vehicle.ignition": "run"}
    store.ingest(2, frame(1), now=0.4)
    assert store.fresh(now=0.5) == {"vehicle.ignition": "off"}          # placeholder territory
    store.ingest(2, frame(4), now=0.6)
    assert "vehicle.cabin_temp" in store.fresh(now=0.7)
    # The ignition reading going stale takes the conditional field with it.
    store.ingest(1, frame(22), now=20.0)
    assert store.fresh(now=20.1) == {}
