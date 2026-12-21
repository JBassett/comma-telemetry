"""Minimal DBC reader and CAN signal decoder.

Supports what the agent needs: BO_, SG_ and VAL_ lines, big and little
endian signals, signed and unsigned values. It ignores multiplexed
signals, checksums and counters.

The agent carries its own decoder so that it does not depend on opendbc's
parser, whose API differs between openpilot forks and versions.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

_BO = re.compile(r"^BO_ (\d+) (\w+) *: *(\d+) (\w+)")
_SG = re.compile(
    r"^\s*SG_ (\w+) : (\d+)\|(\d+)@([01])([+-]) "
    r"\(([^,]+),([^)]+)\) \[([^|]*)\|([^\]]*)\] \"([^\"]*)\""
)
_VAL = re.compile(r"^VAL_ (\d+) (\w+) (.*);")
_VAL_ITEM = re.compile(r"(-?\d+) \"([^\"]*)\"")


@dataclass(frozen=True)
class Signal:
    name: str
    start_bit: int
    size: int
    little_endian: bool
    signed: bool
    factor: float
    offset: float
    unit: str = ""

    def raw(self, data: bytes) -> int | None:
        """Return the raw integer, or None when the frame is too short."""
        total_bits = len(data) * 8
        mask = (1 << self.size) - 1
        if self.little_endian:
            if self.start_bit + self.size > total_bits:
                return None
            value = (int.from_bytes(data, "little") >> self.start_bit) & mask
        else:
            # DBC big-endian start bits name the most significant bit, with
            # bit 7 as the first bit of each byte.
            first = (self.start_bit // 8) * 8 + (7 - self.start_bit % 8)
            end = first + self.size
            if end > total_bits:
                return None
            value = (int.from_bytes(data, "big") >> (total_bits - end)) & mask
        if self.signed and value >> (self.size - 1):
            value -= 1 << self.size
        return value

    def decode(self, data: bytes) -> float | None:
        raw = self.raw(data)
        if raw is None:
            return None
        return raw * self.factor + self.offset


@dataclass
class Message:
    address: int
    name: str
    size: int
    signals: dict[str, Signal] = field(default_factory=dict)


@dataclass
class Dbc:
    path: str
    by_name: dict[str, Message] = field(default_factory=dict)
    by_address: dict[int, Message] = field(default_factory=dict)
    # (address, signal name) -> {raw value: label}
    value_labels: dict[tuple[int, str], dict[int, str]] = field(default_factory=dict)


def parse_dbc(text: str, path: str = "<string>") -> Dbc:
    dbc = Dbc(path=path)
    current: Message | None = None
    for line in text.splitlines():
        if match := _BO.match(line):
            current = Message(address=int(match[1]), name=match[2], size=int(match[3]))
            if current.name in dbc.by_name or current.address in dbc.by_address:
                raise ValueError(f"{path}: duplicate message {current.name} ({current.address})")
            dbc.by_name[current.name] = current
            dbc.by_address[current.address] = current
        elif match := _SG.match(line):
            if current is None:
                raise ValueError(f"{path}: signal {match[1]} appears before any message")
            signal = Signal(
                name=match[1],
                start_bit=int(match[2]),
                size=int(match[3]),
                little_endian=match[4] == "1",
                signed=match[5] == "-",
                factor=float(match[6]),
                offset=float(match[7]),
                unit=match[10],
            )
            if signal.name in current.signals:
                raise ValueError(f"{path}: duplicate signal {signal.name} in {current.name}")
            current.signals[signal.name] = signal
        elif match := _VAL.match(line):
            labels = {int(value): label for value, label in _VAL_ITEM.findall(match[3])}
            dbc.value_labels[(int(match[1]), match[2])] = labels
        elif not line.startswith((" ", "\t")):
            # Any other top-level statement ends the current message block.
            if line.strip():
                current = None
    return dbc


def load_dbc(path: str | Path) -> Dbc:
    path = Path(path)
    return parse_dbc(path.read_text(encoding="utf-8"), str(path))
