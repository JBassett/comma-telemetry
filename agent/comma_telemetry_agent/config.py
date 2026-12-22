"""Agent configuration, read from config.json next to the agent."""
from __future__ import annotations

import json
from dataclasses import dataclass, fields
from pathlib import Path


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    # Home Assistant webhook URL shown by the integration's setup dialog.
    webhook_url: str
    # Seconds between posts while driving or charging on an unmetered network.
    interval_active_s: float = 2.0
    # Same, on a metered network such as LTE.
    interval_metered_s: float = 5.0
    # While parked with the CAN bus still awake.
    interval_idle_s: float = 60.0
    # Heartbeat while parked with the bus asleep. Keep it well under the
    # integration's online timeout (300 s).
    interval_asleep_s: float = 120.0
    # Force a vehicle profile by file name (without .toml) instead of using
    # the car fingerprint.
    profile: str | None = None
    # Read the fork's own lifetime counters when it has them.
    fork_stats: bool = True
    # Let Home Assistant ask for a newer release of the agent. See update.py.
    allow_updates: bool = True


def load_config(path: str | Path) -> Config:
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as err:
        raise ConfigError(f"{path} does not exist. Copy config.example.json and set webhook_url.") from err
    except json.JSONDecodeError as err:
        raise ConfigError(f"{path} is not valid JSON: {err}") from err

    known = {f.name for f in fields(Config)}
    unknown = sorted(set(raw) - known)
    if unknown:
        raise ConfigError(f"{path}: unknown keys {unknown}")
    url = raw.get("webhook_url", "")
    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
        raise ConfigError(f"{path}: webhook_url must be an http(s) URL")
    try:
        return Config(**raw)
    except TypeError as err:
        raise ConfigError(f"{path}: {err}") from err
