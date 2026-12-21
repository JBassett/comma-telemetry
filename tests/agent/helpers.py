"""Shared helpers for agent tests."""
from __future__ import annotations

import importlib.util
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
PROFILES = ROOT / "agent" / "profiles"
LIGHTNING = PROFILES / "FORD_F_150_LIGHTNING_MK1.toml"


def load_catalog():
    """Load the integration's field catalog without importing Home Assistant."""
    path = ROOT / "custom_components" / "comma_telemetry" / "catalog.py"
    spec = importlib.util.spec_from_file_location("comma_telemetry_catalog", path)
    module = importlib.util.module_from_spec(spec)
    import sys

    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def pack(message, values: dict[str, float]) -> bytes:
    """Build a CAN frame holding the given physical signal values."""
    total_bits = message.size * 8
    word = 0
    for name, value in values.items():
        signal = message.signals[name]
        raw = int(round((value - signal.offset) / signal.factor)) & ((1 << signal.size) - 1)
        if signal.little_endian:
            raise NotImplementedError
        first = (signal.start_bit // 8) * 8 + (7 - signal.start_bit % 8)
        word |= raw << (total_bits - first - signal.size)
    return word.to_bytes(message.size, "big")


class FakeMessaging:
    """Stands in for openpilot's cereal.messaging in tests."""

    def __init__(self) -> None:
        self.queues: dict[str, list] = defaultdict(list)

    def sub_sock(self, name, conflate=False):
        return name

    def recv_one_or_none(self, sock):
        queue = self.queues[sock]
        if not queue:
            return None
        newest = queue[-1]
        queue.clear()
        return newest

    def drain_sock_raw(self, sock):
        items = list(self.queues[sock])
        self.queues[sock].clear()
        return items

    def log_from_bytes(self, raw):
        return raw

    def push(self, service: str, value) -> None:
        self.queues[service].append(SimpleNamespace(**{service: value}))

    def push_can(self, frames: list[tuple[int, bytes, int]]) -> None:
        self.push("can", [SimpleNamespace(address=a, dat=d, src=s) for a, d, s in frames])


class FakeSender:
    def __init__(self) -> None:
        self.latest: list[dict] = []
        self.durable: list[dict] = []

    def submit_latest(self, message: dict) -> None:
        self.latest.append(message)

    def enqueue_durable(self, message: dict) -> None:
        self.durable.append(message)
