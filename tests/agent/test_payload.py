import json
from pathlib import Path

import jsonschema
import pytest
from comma_telemetry_agent import payload

from .helpers import ROOT

SCHEMA = json.loads((ROOT / "schema" / "telemetry-v1.schema.json").read_text())


def validate(message):
    jsonschema.validate(message, SCHEMA)


@pytest.mark.parametrize("path", sorted((ROOT / "schema" / "examples").glob("*.json")), ids=lambda p: p.name)
def test_examples_match_the_schema(path: Path):
    validate(json.loads(path.read_text()))


def test_telemetry_message_matches_the_schema():
    message = payload.telemetry(
        1_700_000_000.123456,
        {"id": "abc", "type": "mici", "branch": None},
        {"fingerprint": "FORD_F_150_LIGHTNING_MK1", "brand": None},
        {"vehicle.speed": 88.123456, "vehicle.gear": "drive", "charging.active": False,
         "location.latitude": 40.1234567891, "bad": float("nan"), "none": None, "fork.drives": 12},
    )
    validate(json.loads(json.dumps(message)))
    assert message["fields"]["vehicle.speed"] == 88.123
    assert message["fields"]["location.latitude"] == 40.123457
    assert "bad" not in message["fields"] and "none" not in message["fields"]
    assert "branch" not in message["device"] and "brand" not in message["vehicle"]


def test_drive_summary_matches_the_schema():
    from comma_telemetry_agent.drive import DriveTracker

    tracker = DriveTracker()
    summary = None
    for second in range(0, 200):
        tracker.update(1e9 + second, second, {"openpilot.onroad": True, "vehicle.speed": 50.0,
                                               "hv_battery.power": 20.0}, {})
    summary = tracker.update(1e9 + 200, 200, {"openpilot.onroad": False}, {})
    assert summary is not None
    validate(payload.drive_summary(1e9 + 200, {}, {}, summary))


def test_schema_rejects_a_message_without_fields():
    with pytest.raises(jsonschema.ValidationError):
        validate({"schema": 1, "type": "telemetry", "ts": 1.0, "agent": {"version": "x"}, "device": {}, "vehicle": {}})
