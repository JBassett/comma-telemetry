import uuid

import pytest
from comma_telemetry_agent.drive import DriveTracker


def run(tracker, samples, start_wall=1_000_000.0):
    """samples: list of (seconds since start, fields, internal). Returns summaries."""
    out = []
    for offset, fields, internal in samples:
        summary = tracker.update(start_wall + offset, 100.0 + offset, fields, internal)
        if summary:
            out.append(summary)
    return out


def test_a_simple_drive():
    tracker = DriveTracker()
    samples = []
    for second in range(0, 601):
        samples.append((second, {
            "openpilot.onroad": True,
            "openpilot.engaged": 60 <= second < 540,
            "openpilot.lat_active": 60 <= second < 540,
            "vehicle.speed": 72.0,                      # 1.2 km per minute
            "hv_battery.energy_remaining": 80.0 - second * 0.005,
            "hv_battery.soc_displayed": 80.0 - second * 0.005,
        }, {}))
    samples.append((601, {"openpilot.onroad": False}, {}))
    (summary,) = run(tracker, samples)

    assert summary["duration_s"] == pytest.approx(600, abs=1)
    assert summary["distance_km"] == pytest.approx(12.0, abs=0.05)
    assert summary["engaged_s"] == pytest.approx(480, abs=1)
    assert summary["engaged_km"] == pytest.approx(9.6, abs=0.05)
    assert summary["disengagements"] == 1
    assert summary["energy_used_kwh"] == pytest.approx(3.0, abs=0.01)
    assert summary["energy_source"] == "energy_remaining"
    assert summary["soc_start"] == 80.0
    assert summary["max_speed_kph"] == 72.0
    assert uuid.UUID(summary["id"])
    assert summary["start_ts"] == 1_000_000.0
    assert summary["end_ts"] == 1_000_601.0
    assert not tracker.active


def drive_samples(minutes):
    samples = [(s, {"openpilot.onroad": True, "vehicle.speed": 60.0}, {}) for s in range(0, minutes * 60 + 1)]
    samples.append((minutes * 60 + 1, {"openpilot.onroad": False}, {}))
    return samples


def test_drives_after_a_reboot_get_different_ids():
    # The comma boots at the same wall time every time, so two drives can start at
    # the same second on its clock. They must not share an ID.
    first = run(DriveTracker(), drive_samples(2))
    second = run(DriveTracker(), drive_samples(2))
    assert first[0]["start_ts"] == second[0]["start_ts"]
    assert first[0]["id"] != second[0]["id"]


def test_start_time_comes_from_the_end_when_the_clock_is_corrected_mid_drive():
    stale_boot_clock = 1_792_079_892.0      # 2026-10-15, where the comma's clock starts after a boot
    corrected_by = 5_615_600.0              # the jump when it syncs, about 65 days
    tracker = DriveTracker()
    results = []
    for second in range(0, 601):
        wall = stale_boot_clock + second + (corrected_by if second >= 30 else 0.0)
        results.append(tracker.update(wall, 100.0 + second, {"openpilot.onroad": True, "vehicle.speed": 60.0}, {}))
    end_wall = stale_boot_clock + corrected_by + 601
    results.append(tracker.update(end_wall, 701.0, {"openpilot.onroad": False}, {}))

    (summary,) = [result for result in results if result]
    assert summary["end_ts"] == round(end_wall, 1)
    assert summary["start_ts"] == round(end_wall - 601, 1)
    assert summary["duration_s"] == pytest.approx(600, abs=1)


def test_energy_falls_back_to_integrated_power():
    tracker = DriveTracker()
    samples = [(s, {"openpilot.onroad": True, "vehicle.speed": 60.0, "hv_battery.power": 36.0}, {})
               for s in range(0, 101)]
    samples.append((101, {"openpilot.onroad": False}, {}))
    (summary,) = run(tracker, samples)
    assert summary["energy_used_kwh"] == pytest.approx(1.0, abs=0.01)   # 36 kW for 100 s
    assert summary["energy_source"] == "integrated_power"


def test_steering_overrides_count_rising_edges_while_engaged():
    tracker = DriveTracker()
    pressed = {10, 11, 12, 40, 41}
    samples = [(s, {"openpilot.onroad": True, "openpilot.engaged": True, "vehicle.speed": 50.0},
                {"steering_pressed": s in pressed}) for s in range(0, 61)]
    samples.append((61, {"openpilot.onroad": False}, {}))
    (summary,) = run(tracker, samples)
    assert summary["steering_overrides"] == 2


def test_short_or_stationary_ignition_cycles_are_not_drives():
    tracker = DriveTracker()
    samples = [(s, {"openpilot.onroad": True, "vehicle.speed": 0.0}, {}) for s in range(0, 300)]
    samples.append((300, {"openpilot.onroad": False}, {}))
    assert run(tracker, samples) == []


def test_gaps_are_not_integrated():
    tracker = DriveTracker()
    samples = [(0, {"openpilot.onroad": True, "vehicle.speed": 100.0}, {}),
               (1, {"openpilot.onroad": True, "vehicle.speed": 100.0}, {}),
               (3601, {"openpilot.onroad": True, "vehicle.speed": 100.0}, {}),  # an hour-long stall
               (3700, {"openpilot.onroad": False}, {})]
    assert run(tracker, samples) == []   # only a few seconds were counted, below the minimum


def positioned_drive(fix_from, fix_until, seconds=600):
    """A drive north at 60 km/h, with a GPS fix only between the two times."""
    tracker = DriveTracker()
    samples = []
    for second in range(0, seconds + 1):
        fields = {"openpilot.onroad": True, "vehicle.speed": 60.0}
        if fix_from <= second <= fix_until:
            fields |= {"location.latitude": 40.0 + second / 1000, "location.longitude": -75.0}
        samples.append((second, fields, {}))
    # While parked the agent keeps sending the last fix. It is not part of the drive.
    samples.append((seconds + 1, {"openpilot.onroad": False, "location.latitude": 50.0,
                                  "location.longitude": -80.0}, {}))
    (summary,) = run(tracker, samples)
    return {key: value for key, value in summary.items() if key.endswith("itude")}


def test_a_drive_has_its_start_and_end_position():
    assert positioned_drive(fix_from=5, fix_until=590) == {
        "start_latitude": 40.005, "start_longitude": -75.0, "end_latitude": 40.59, "end_longitude": -75.0,
    }


def test_a_position_far_from_the_start_or_end_is_left_out():
    # 60 km/h is 1 km a minute, so these fixes are 2 km from the start and the end.
    assert set(positioned_drive(fix_from=120, fix_until=600)) == {"end_latitude", "end_longitude"}
    assert set(positioned_drive(fix_from=0, fix_until=480)) == {"start_latitude", "start_longitude"}


def test_a_drive_without_gps_has_no_positions():
    assert positioned_drive(fix_from=1, fix_until=0) == {}
