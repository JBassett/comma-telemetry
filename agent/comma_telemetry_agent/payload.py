"""Builds the JSON messages the agent posts. Pure logic.

The format is described in schema/telemetry-v1.schema.json.
"""
from __future__ import annotations

import math

from . import SCHEMA_VERSION, __version__


def clean_fields(fields: dict) -> dict:
    """Round floats and drop values JSON or Home Assistant cannot use."""
    cleaned = {}
    for key, value in fields.items():
        if value is None:
            continue
        if isinstance(value, bool) or isinstance(value, str):
            cleaned[key] = value
        elif isinstance(value, int):
            cleaned[key] = value
        elif isinstance(value, float):
            if math.isfinite(value):
                # Coordinates need more digits than everything else.
                digits = 6 if key in ("location.latitude", "location.longitude") else 3
                cleaned[key] = round(value, digits)
    return cleaned


def _envelope(kind: str, ts: float, device: dict, vehicle: dict, agent: dict | None = None) -> dict:
    return {
        "schema": SCHEMA_VERSION,
        "type": kind,
        "ts": round(ts, 3),
        "agent": {"version": __version__, **(agent or {})},
        "device": {k: v for k, v in device.items() if v is not None},
        "vehicle": {k: v for k, v in vehicle.items() if v is not None},
    }


def telemetry(ts: float, device: dict, vehicle: dict, fields: dict, agent: dict | None = None) -> dict:
    message = _envelope("telemetry", ts, device, vehicle, agent)
    message["fields"] = clean_fields(fields)
    return message


def drive_summary(ts: float, device: dict, vehicle: dict, drive: dict) -> dict:
    message = _envelope("drive_summary", ts, device, vehicle)
    message["drive"] = drive
    return message
