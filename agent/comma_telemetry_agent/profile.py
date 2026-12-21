"""Vehicle profiles: which CAN signals map to which telemetry fields.

A profile is a TOML file plus a small DBC. The agent picks the profile whose
`fingerprints` list contains the openpilot car fingerprint.
"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .dbc import Dbc, Message, Signal, load_dbc

# How a signal mapping was established. See docs/signals.md.
EVIDENCE_LEVELS = ("validated", "observed", "openpilot", "pr4108", "dbc")

DEFAULT_MAX_AGE_S = 15.0


@dataclass(frozen=True)
class SignalMap:
    field: str
    message: str
    signal: str
    evidence: str
    max_age_s: float = DEFAULT_MAX_AGE_S
    scale: float = 1.0
    offset: float = 0.0
    valid_min: float | None = None
    valid_max: float | None = None
    # Raw value -> field value. Labels for enum sensors, true/false for binary
    # sensors, numbers for coded settings. Raw values not listed are dropped.
    value_map: dict[int, str | bool | float] | None = None
    # Report this field only while another field of the profile holds one of
    # these values: (field name, allowed values). For signals that carry a
    # placeholder in some states, such as cabin temperature with the car off.
    when: tuple[str, tuple] | None = None

    def convert(self, decoded: float) -> float | str | bool | None:
        """Turn a decoded DBC value into the field value, or None to drop it."""
        if self.value_map is not None:
            return self.value_map.get(int(round(decoded)))
        if self.valid_min is not None and decoded < self.valid_min:
            return None
        if self.valid_max is not None and decoded > self.valid_max:
            return None
        return decoded * self.scale + self.offset


@dataclass(frozen=True)
class EvParams:
    """Tuning for the derived EV fields in derive.py."""

    # Pack current more negative than this while parked counts as charging.
    charging_current_threshold_a: float = 1.0
    # Charging power above this is taken to be DC fast charging.
    dc_power_threshold_kw: float = 20.0


@dataclass
class Profile:
    key: str
    name: str
    fingerprints: tuple[str, ...]
    bus: int
    dbc: Dbc
    signals: list[SignalMap] = field(default_factory=list)
    ev: EvParams = field(default_factory=EvParams)

    def lookup(self, mapping: SignalMap) -> tuple[Message, Signal]:
        message = self.dbc.by_name[mapping.message]
        return message, message.signals[mapping.signal]


class ProfileError(ValueError):
    pass


def _map_value(value: object) -> str | bool | float:
    """Keep TOML booleans and numbers as they are. Anything else is a label."""
    return value if isinstance(value, (bool, int, float)) else str(value)


def _parse_when(path: Path, field_name: str, raw: object) -> tuple[str, tuple] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) != {"field", "in"} or not isinstance(raw["in"], list) or not raw["in"]:
        raise ProfileError(f'{path}: {field_name}: \'when\' must look like {{ field = "x.y", in = ["a", "b"] }}')
    return str(raw["field"]), tuple(raw["in"])


def load_profile(path: str | Path) -> Profile:
    path = Path(path)
    with path.open("rb") as handle:
        raw = tomllib.load(handle)

    try:
        dbc = load_dbc(path.parent / raw["dbc"])
        profile = Profile(
            key=path.stem,
            name=raw["name"],
            fingerprints=tuple(raw["fingerprints"]),
            bus=int(raw.get("bus", 0)),
            dbc=dbc,
            ev=EvParams(**raw.get("ev", {})),
        )
    except KeyError as err:
        raise ProfileError(f"{path}: missing key {err}") from err
    except TypeError as err:
        raise ProfileError(f"{path}: bad [ev] section: {err}") from err

    for field_name, spec in raw.get("signals", {}).items():
        value_map = spec.get("map")
        mapping = SignalMap(
            field=field_name,
            message=spec["message"],
            signal=spec["signal"],
            evidence=spec.get("evidence", "dbc"),
            max_age_s=float(spec.get("max_age_s", DEFAULT_MAX_AGE_S)),
            scale=float(spec.get("scale", 1.0)),
            offset=float(spec.get("offset", 0.0)),
            valid_min=spec.get("valid_min"),
            valid_max=spec.get("valid_max"),
            value_map={int(k): _map_value(v) for k, v in value_map.items()} if value_map else None,
            when=_parse_when(path, field_name, spec.get("when")),
        )
        if mapping.evidence not in EVIDENCE_LEVELS:
            raise ProfileError(f"{path}: {field_name}: unknown evidence level {mapping.evidence!r}")
        message = dbc.by_name.get(mapping.message)
        if message is None or mapping.signal not in message.signals:
            raise ProfileError(f"{path}: {field_name}: {mapping.message}.{mapping.signal} is not in {dbc.path}")
        profile.signals.append(mapping)

    known = {mapping.field for mapping in profile.signals}
    for mapping in profile.signals:
        if mapping.when is None:
            continue
        other = mapping.when[0]
        if other not in known or other == mapping.field:
            raise ProfileError(f"{path}: {mapping.field}: 'when' names {other!r}, which is not another field here")
    return profile


def find_profile(profiles_dir: str | Path, fingerprint: str) -> Profile | None:
    """Return the profile that lists this fingerprint, or None."""
    for path in sorted(Path(profiles_dir).glob("*.toml")):
        profile = load_profile(path)
        if fingerprint in profile.fingerprints or fingerprint == profile.key:
            return profile
    return None
