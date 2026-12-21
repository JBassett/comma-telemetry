"""Holds the latest decoded CAN signal values for a profile.

Pure logic with no openpilot imports, so it can be tested anywhere.
"""
from __future__ import annotations

from dataclasses import dataclass

from .dbc import Signal
from .profile import Profile, SignalMap


@dataclass
class _Entry:
    mapping: SignalMap
    signal: Signal


class SignalStore:
    def __init__(self, profile: Profile) -> None:
        self.profile = profile
        self._by_address: dict[int, list[_Entry]] = {}
        for mapping in profile.signals:
            message, signal = profile.lookup(mapping)
            self._by_address.setdefault(message.address, []).append(_Entry(mapping, signal))
        self._max_age = {m.field: m.max_age_s for m in profile.signals}
        self._when = {m.field: m.when for m in profile.signals if m.when is not None}
        # field -> (value, monotonic time it was last seen)
        self._values: dict[str, tuple[float | str | bool, float]] = {}

    @property
    def addresses(self) -> frozenset[int]:
        return frozenset(self._by_address)

    def ingest(self, address: int, data: bytes, now: float) -> None:
        """Decode one CAN frame. `now` is a monotonic time in seconds."""
        for entry in self._by_address.get(address, ()):
            decoded = entry.signal.decode(data)
            if decoded is None:
                continue
            value = entry.mapping.convert(decoded)
            if value is None:
                # Out of range or unmapped: let the previous value age out
                # instead of reporting a sentinel.
                continue
            self._values[entry.mapping.field] = (value, now)

    def fresh(self, now: float) -> dict[str, float | str | bool]:
        """Fields seen within their max age. Stale values never stand in for live ones."""
        current = {
            name: value
            for name, (value, seen) in self._values.items()
            if now - seen <= self._max_age[name]
        }
        # A conditional field needs its condition to be both known and met.
        for name, (other, allowed) in self._when.items():
            if name in current and current.get(other) not in allowed:
                del current[name]
        return current
