from comma_telemetry_agent.census import Census, format_report, parse_uds
from comma_telemetry_agent.profile import load_profile

from .helpers import LIGHTNING, pack


def test_census_reports_presence_values_and_constants():
    profile = load_profile(LIGHTNING)
    census = Census(profile.dbc, bus=0, profile=profile)
    soc = profile.dbc.by_name["Battery_Traction_4_FD1"]
    stuck = profile.dbc.by_name["Battery_Traction_1_FD1"]
    for i in range(10):
        census.add(0, soc.address, pack(soc, {"BattTracSoc_Pc_Dsply": 70.0 + i * 0.5}), now=i * 0.1)
        census.add(0, stuck.address, pack(stuck, {"BattTrac_U_Actl": 350.0, "BattTrac_I_Actl": -750.0}), now=i * 0.1)
        census.add(1, 0x123, bytes(8), now=i * 0.1)          # another bus, not in the DBC

    report = census.report()
    by_name = {m["name"]: m for m in report["messages"]}
    assert report["addresses_per_bus"] == {"0": 2, "1": 1}
    assert report["frames_per_bus"] == {"0": 20, "1": 10}

    present = by_name["Battery_Traction_4_FD1"]
    assert present["present"] and present["count"] == 10
    assert abs(present["rate_hz"] - 10.0) < 0.5
    dsply = next(s for s in present["signals"] if s["name"] == "BattTracSoc_Pc_Dsply")
    assert dsply["field"] == "hv_battery.soc_displayed" and dsply["evidence"] == "observed"
    assert dsply["min"] == 70.0 and dsply["max"] == 74.5 and not dsply["constant"]

    current = next(s for s in by_name["Battery_Traction_1_FD1"]["signals"] if s["name"] == "BattTrac_I_Actl")
    assert current["constant"] and current["field"] is None

    assert not by_name["Tire_Pressure_Data_FD1"]["present"]
    assert len(report["all_frames"]) == 3

    text = format_report(report)
    assert "MISSING" in text and "hv_battery.soc_displayed (observed)" in text and "(constant)" in text


def test_frames_on_other_buses_are_not_decoded():
    profile = load_profile(LIGHTNING)
    census = Census(profile.dbc, bus=0, profile=profile)
    soc = profile.dbc.by_name["Battery_Traction_4_FD1"]
    census.add(2, soc.address, pack(soc, {"BattTracSoc_Pc_Dsply": 70.0}), now=0.0)
    assert census.current_values()["Battery_Traction_4_FD1.BattTracSoc_Pc_Dsply"] is None


def test_parse_uds_recognises_read_by_identifier():
    assert parse_uds(bytes.fromhex("0322150500000000")) == ("request", 0x1505, b"", False)
    assert parse_uds(bytes.fromhex("0462dd052b000000")) == ("reply", 0xDD05, b"\x2b", False)
    assert parse_uds(bytes.fromhex("0562150512340000")) == ("reply", 0x1505, b"\x12\x34", False)
    # First frame of a 20-byte reply: only the first three value bytes fit.
    assert parse_uds(bytes.fromhex("101462f190414243")) == ("reply", 0xF190, b"ABC", True)
    # The module refused (reason 0x31, request out of range).
    assert parse_uds(bytes.fromhex("037f223100000000")) == ("refused", None, b"\x31", False)


def test_parse_uds_ignores_everything_else():
    assert parse_uds(bytes.fromhex("2144454647484950")) is None   # consecutive frame
    assert parse_uds(bytes.fromhex("3000000000000000")) is None   # flow control
    assert parse_uds(bytes.fromhex("023e000000000000")) is None   # tester present
    assert parse_uds(bytes.fromhex("0141")) is None               # too short


def test_census_keeps_diagnostic_replies_per_identifier():
    profile = load_profile(LIGHTNING)
    census = Census(profile.dbc, bus=0, profile=profile)
    for i, value in enumerate((0x2B, 0x2B, 0x2C)):
        census.add(0, 0x7DF, bytes.fromhex("0322dd0500000000"), now=float(i))
        census.add(0, 0x768, bytes.fromhex(f"0462dd05{value:02x}000000"), now=i + 0.01)
    census.add(0, 0x7EE, bytes.fromhex("04621e1246000000"), now=3.0)
    census.add(0, 0x7EE, bytes.fromhex("0462481f41000000"), now=3.1)
    # The same bytes on an ordinary address are not diagnostics.
    census.add(0, 0x415, bytes.fromhex("0462dd052b000000"), now=3.2)

    report = census.report()
    replies = {(d["hex"], d["identifier"]): d for d in report["diagnostics"] if d["kind"] == "reply"}
    assert set(replies) == {("0x768", "0xDD05"), ("0x7EE", "0x1E12"), ("0x7EE", "0x481F")}
    outside = replies[("0x768", "0xDD05")]
    assert outside["count"] == 3 and outside["last_value"] == "2c" and outside["distinct_values"] == 2
    requests = [d for d in report["diagnostics"] if d["kind"] == "request"]
    assert [(d["hex"], d["identifier"], d["count"]) for d in requests] == [("0x7DF", "0xDD05", 3)]

    text = format_report(report)
    assert "Diagnostic replies seen" in text and "identifier 0x481F" in text


def test_report_says_nothing_about_diagnostics_when_nobody_polls():
    profile = load_profile(LIGHTNING)
    census = Census(profile.dbc, bus=0, profile=profile)
    census.add(0, 0x415, bytes(8), now=0.0)
    report = census.report()
    assert report["diagnostics"] == []
    assert "Diagnostic replies" not in format_report(report)
