import pytest
from comma_telemetry_agent.profile import EVIDENCE_LEVELS, ProfileError, find_profile, load_profile

from .helpers import LIGHTNING, PROFILES, load_catalog


def test_lightning_profile_loads():
    profile = load_profile(LIGHTNING)
    assert profile.key == "FORD_F_150_LIGHTNING_MK1"
    assert profile.bus == 0
    assert profile.ev.dc_power_threshold_kw == 20.0
    fields = {m.field for m in profile.signals}
    assert {"hv_battery.soc_displayed", "hv_battery.current", "vehicle.gear", "tires.fl_pressure"} <= fields


@pytest.mark.parametrize("path", sorted(PROFILES.glob("*.toml")), ids=lambda p: p.stem)
def test_every_profile_uses_known_fields_and_evidence(path):
    catalog = load_catalog().FIELDS
    profile = load_profile(path)
    assert profile.fingerprints
    for mapping in profile.signals:
        assert mapping.field in catalog, f"{mapping.field} is not in the catalog"
        assert mapping.evidence in EVIDENCE_LEVELS
        spec = catalog[mapping.field]
        if mapping.value_map:
            values = list(mapping.value_map.values())
            if spec.platform == "binary_sensor":
                assert all(isinstance(v, bool) for v in values), f"{mapping.field} must map to true or false"
            elif spec.options:
                assert set(values) <= set(spec.options), f"{mapping.field} maps to a label the catalog does not list"
            else:
                numbers = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values)
                assert numbers, f"{mapping.field} has no options in the catalog, so it must map to numbers"
        elif spec.platform == "binary_sensor":
            raise AssertionError(f"{mapping.field} is a binary sensor and needs a map to true or false")


def test_find_profile_by_fingerprint():
    assert find_profile(PROFILES, "FORD_F_150_LIGHTNING_MK1").name == "Ford F-150 Lightning"
    assert find_profile(PROFILES, "TOYOTA_COROLLA_TSS2") is None


def test_unknown_signal_is_rejected(tmp_path):
    (tmp_path / "x.dbc").write_text('BO_ 1 M: 8 X\n SG_ S : 7|8@0+ (1,0) [0|255] "" X\n')
    (tmp_path / "bad.toml").write_text(
        'name = "x"\nfingerprints = ["X"]\ndbc = "x.dbc"\n'
        '[signals."vehicle.speed"]\nmessage = "M"\nsignal = "NOPE"\n'
    )
    with pytest.raises(ProfileError):
        load_profile(tmp_path / "bad.toml")


def test_a_map_can_hold_labels_booleans_and_numbers(tmp_path):
    (tmp_path / "x.dbc").write_text('BO_ 1 M: 8 X\n SG_ S : 7|8@0+ (1,0) [0|255] "" X\n')
    (tmp_path / "ok.toml").write_text(
        'name = "x"\nfingerprints = ["X"]\ndbc = "x.dbc"\n'
        '[signals."vehicle.gear"]\nmessage = "M"\nsignal = "S"\nmap = { 0 = "park", 3 = "drive" }\n'
        '[signals."charging.plugged_in"]\nmessage = "M"\nsignal = "S"\nmap = { 0 = false, 1 = true }\n'
        '[signals."charging.target_soc"]\nmessage = "M"\nsignal = "S"\nmap = { 3 = 85, 4 = 80 }\n'
    )
    by_field = {m.field: m for m in load_profile(tmp_path / "ok.toml").signals}
    assert by_field["vehicle.gear"].convert(3.0) == "drive"
    assert by_field["charging.plugged_in"].convert(1.0) is True
    assert by_field["charging.plugged_in"].convert(0.0) is False
    assert by_field["charging.target_soc"].convert(3.0) == 85
    # A raw value the map does not list is dropped, not passed through.
    assert by_field["charging.target_soc"].convert(9.0) is None


def _profile_with(tmp_path, when: str):
    (tmp_path / "x.dbc").write_text('BO_ 1 M: 8 X\n SG_ S : 7|8@0+ (1,0) [0|255] "" X\n')
    (tmp_path / "p.toml").write_text(
        'name = "x"\nfingerprints = ["X"]\ndbc = "x.dbc"\n'
        '[signals."vehicle.ignition"]\nmessage = "M"\nsignal = "S"\nmap = { 1 = "off", 4 = "run" }\n'
        f'[signals."vehicle.cabin_temp"]\nmessage = "M"\nsignal = "S"\nwhen = {when}\n'
    )
    return tmp_path / "p.toml"


def test_when_is_loaded(tmp_path):
    profile = load_profile(_profile_with(tmp_path, '{ field = "vehicle.ignition", in = ["run"] }'))
    by_field = {m.field: m for m in profile.signals}
    assert by_field["vehicle.cabin_temp"].when == ("vehicle.ignition", ("run",))
    assert by_field["vehicle.ignition"].when is None


@pytest.mark.parametrize(
    "when",
    [
        '{ field = "vehicle.speed", in = ["run"] }',          # not a field of this profile
        '{ field = "vehicle.cabin_temp", in = ["run"] }',     # itself
        '{ field = "vehicle.ignition" }',                     # no values
        '{ field = "vehicle.ignition", in = [] }',
        '"vehicle.ignition"',
    ],
)
def test_a_bad_when_is_rejected(tmp_path, when):
    with pytest.raises(ProfileError):
        load_profile(_profile_with(tmp_path, when))


def test_lightning_cabin_temperature_depends_on_ignition():
    by_field = {m.field: m for m in load_profile(LIGHTNING).signals}
    assert by_field["vehicle.cabin_temp"].when == ("vehicle.ignition", ("run", "start"))
