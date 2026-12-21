"""Counts what is on the CAN bus and checks it against a DBC.

Used by tools/discover.py to answer two questions on a real car: which of
the messages a profile needs are present, and do their decoded values look
right. Pure logic, so it can be tested without a car.

It also notes diagnostic replies that pass by. When another tool polls the
car (an AutoPi or an OBD dongle), its answers are a second source to
compare the passive signals with. The census only listens.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .dbc import Dbc
from .profile import Profile

# Stop tracking distinct payloads past this many; "changes a lot" is enough.
MAX_DISTINCT = 64

# 11-bit CAN IDs used for diagnostics (ISO 15765-4 and Ford's module addresses).
DIAG_FIRST = 0x700
DIAG_LAST = 0x7FF

_READ_DID = 0x22
_READ_DID_REPLY = 0x62
_NEGATIVE = 0x7F


def is_diagnostic(address: int) -> bool:
    return DIAG_FIRST <= address <= DIAG_LAST


def parse_uds(data: bytes) -> tuple[str, int | None, bytes, bool] | None:
    """Recognise a UDS read-data-by-identifier exchange in one CAN frame.

    Returns (kind, identifier, value, truncated), or None for anything else.
    kind is "request", "reply" or "refused". A reply longer than one frame
    is reported from its first frame with truncated set, holding only the
    first bytes of the value.
    """
    if len(data) < 4:
        return None
    frame_type = data[0] >> 4
    if frame_type == 0:  # single frame
        payload = data[1:1 + (data[0] & 0x0F)]
        truncated = False
    elif frame_type == 1:  # first frame of a longer message
        payload = data[2:]
        truncated = True
    else:
        return None
    if len(payload) < 3:
        return None
    identifier = (payload[1] << 8) | payload[2]
    if payload[0] == _READ_DID:
        return "request", identifier, b"", False
    if payload[0] == _READ_DID_REPLY:
        return "reply", identifier, bytes(payload[3:]), truncated
    if payload[0] == _NEGATIVE and payload[1] == _READ_DID:
        # The refusal names the service, not the identifier. Keep the reason code.
        return "refused", None, bytes(payload[2:3]), False
    return None


@dataclass
class FrameStats:
    count: int = 0
    first_seen: float = 0.0
    last_seen: float = 0.0
    length: int = 0
    last_data: bytes = b""
    distinct: set = field(default_factory=set)

    @property
    def rate_hz(self) -> float:
        span = self.last_seen - self.first_seen
        return (self.count - 1) / span if self.count > 1 and span > 0 else 0.0


@dataclass
class DiagStats:
    count: int = 0
    last_value: bytes = b""
    distinct: set = field(default_factory=set)
    truncated: bool = False


@dataclass
class SignalStats:
    last: float | None = None
    minimum: float | None = None
    maximum: float | None = None
    samples: int = 0

    def add(self, value: float) -> None:
        self.last = value
        self.minimum = value if self.minimum is None else min(self.minimum, value)
        self.maximum = value if self.maximum is None else max(self.maximum, value)
        self.samples += 1


class Census:
    def __init__(self, dbc: Dbc, bus: int, profile: Profile | None = None) -> None:
        self.dbc = dbc
        self.bus = bus
        self.frames: dict[tuple[int, int], FrameStats] = {}
        # (bus, address, kind, identifier) -> what was seen
        self.diagnostics: dict[tuple[int, int, str, int | None], DiagStats] = {}
        self.signals: dict[tuple[str, str], SignalStats] = {
            (message.name, signal): SignalStats()
            for message in dbc.by_name.values()
            for signal in message.signals
        }
        # (message, signal) -> (field, evidence) for signals the profile maps
        self.mapped: dict[tuple[str, str], tuple[str, str]] = {}
        if profile is not None:
            for mapping in profile.signals:
                self.mapped[(mapping.message, mapping.signal)] = (mapping.field, mapping.evidence)

    def add(self, src: int, address: int, data: bytes, now: float) -> None:
        stats = self.frames.get((src, address))
        if stats is None:
            stats = self.frames[(src, address)] = FrameStats(first_seen=now)
        stats.count += 1
        stats.last_seen = now
        stats.length = len(data)
        stats.last_data = data
        if len(stats.distinct) < MAX_DISTINCT:
            stats.distinct.add(data)

        if is_diagnostic(address) and (exchange := parse_uds(data)) is not None:
            kind, identifier, value, truncated = exchange
            diag = self.diagnostics.setdefault((src, address, kind, identifier), DiagStats())
            diag.count += 1
            diag.last_value = value
            diag.truncated = truncated
            if len(diag.distinct) < MAX_DISTINCT:
                diag.distinct.add(value)

        if src != self.bus:
            return
        message = self.dbc.by_address.get(address)
        if message is None:
            return
        for signal in message.signals.values():
            value = signal.decode(data)
            if value is not None:
                self.signals[(message.name, signal.name)].add(value)

    def current_values(self) -> dict[str, float | None]:
        """Latest decoded value per signal, keyed 'Message.Signal'."""
        return {f"{message}.{signal}": stats.last for (message, signal), stats in self.signals.items()}

    def report(self) -> dict:
        """A JSON-serialisable summary."""
        messages = []
        for message in sorted(self.dbc.by_address.values(), key=lambda m: m.address):
            frame = self.frames.get((self.bus, message.address))
            entry = {
                "address": message.address,
                "hex": f"0x{message.address:X}",
                "name": message.name,
                "present": frame is not None,
                "count": frame.count if frame else 0,
                "rate_hz": round(frame.rate_hz, 2) if frame else 0.0,
                "distinct_payloads": len(frame.distinct) if frame else 0,
                "length": frame.length if frame else None,
                "last_data": frame.last_data.hex() if frame else None,
                "signals": [],
            }
            for signal in message.signals.values():
                stats = self.signals[(message.name, signal.name)]
                field_name, evidence = self.mapped.get((message.name, signal.name), (None, None))
                entry["signals"].append(
                    {
                        "name": signal.name,
                        "unit": signal.unit,
                        "field": field_name,
                        "evidence": evidence,
                        "last": stats.last,
                        "min": stats.minimum,
                        "max": stats.maximum,
                        "constant": stats.samples > 1 and stats.minimum == stats.maximum,
                    }
                )
            messages.append(entry)

        buses: dict[int, int] = {}
        frames_per_bus: dict[int, int] = {}
        for (src, _address), stats in self.frames.items():
            buses[src] = buses.get(src, 0) + 1
            frames_per_bus[src] = frames_per_bus.get(src, 0) + stats.count

        return {
            "bus": self.bus,
            "addresses_per_bus": {str(src): count for src, count in sorted(buses.items())},
            "frames_per_bus": {str(src): count for src, count in sorted(frames_per_bus.items())},
            "messages": messages,
            "all_frames": [
                {
                    "bus": src,
                    "hex": f"0x{address:X}",
                    "count": stats.count,
                    "rate_hz": round(stats.rate_hz, 2),
                    "length": stats.length,
                    "distinct_payloads": len(stats.distinct),
                    "last_data": stats.last_data.hex(),
                }
                for (src, address), stats in sorted(self.frames.items())
            ],
            "diagnostics": [
                {
                    "bus": src,
                    "hex": f"0x{address:X}",
                    "kind": kind,
                    "identifier": None if identifier is None else f"0x{identifier:04X}",
                    "count": diag.count,
                    "last_value": diag.last_value.hex(),
                    "distinct_values": len(diag.distinct),
                    "truncated": diag.truncated,
                }
                for (src, address, kind, identifier), diag in sorted(
                    self.diagnostics.items(), key=lambda item: (item[0][0], item[0][1], item[0][2], item[0][3] or 0)
                )
            ],
        }


def format_report(report: dict) -> str:
    """Human-readable version of Census.report()."""
    lines = []
    per_bus = ", ".join(f"bus {bus}: {count}" for bus, count in report["addresses_per_bus"].items())
    lines.append(f"Distinct addresses seen ({per_bus or 'no frames at all'})")
    lines.append("")
    present = [m for m in report["messages"] if m["present"]]
    lines.append(f"{len(present)} of {len(report['messages'])} DBC messages present on bus {report['bus']}")
    lines.append("")
    for message in report["messages"]:
        if message["present"]:
            status = f"{message['rate_hz']:6.1f} Hz, {message['distinct_payloads']:>2} distinct payloads"
        else:
            status = "MISSING"
        lines.append(f"{message['hex']:>6} {message['name']:<30} {status}")
        for signal in message["signals"]:
            if signal["last"] is None:
                value = "-"
            else:
                value = f"{signal['last']:.3f} {signal['unit']}".rstrip()
                if signal["constant"]:
                    value += "  (constant)"
                else:
                    value += f"  [{signal['min']:.3f} .. {signal['max']:.3f}]"
            target = f"-> {signal['field']} ({signal['evidence']})" if signal["field"] else "(not mapped)"
            lines.append(f"         {signal['name']:<26} {value:<42} {target}")

    replies = [d for d in report.get("diagnostics", []) if d["kind"] == "reply"]
    if replies:
        lines.append("")
        lines.append("Diagnostic replies seen. Another tool is polling the car, and its answers are a")
        lines.append("second source to compare with:")
        for reply in replies:
            value = reply["last_value"] or "(empty)"
            if reply["truncated"]:
                value += "... (longer reply, first bytes only)"
            lines.append(
                f"{reply['hex']:>6} identifier {reply['identifier']}  {reply['count']:>4} replies, "
                f"{reply['distinct_values']:>2} distinct, last value {value}"
            )
    return "\n".join(lines)
