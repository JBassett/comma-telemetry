"""Reads the `can` service that pandad publishes and feeds a SignalStore.

Listen only. This module never publishes and never talks to the panda.

Walking every CAN frame in Python is the agent's main CPU cost. A first
measurement on a comma four put a full parse of bus 0 near a tenth of one
core. Telemetry does not need every frame, so the reader samples:

- About once a second it parses the newest FAST_PACKETS packets. A packet
  holds 10 ms of traffic, so this catches every message sent at 10 Hz or
  faster.
- Every SWEEP_EVERY_S seconds it parses everything for SWEEP_FOR_S seconds,
  which catches the slow messages (1 to 2 Hz).
- When the bus wakes up it sweeps at once, so slow signals appear quickly.

Packets that are not parsed are still drained. That costs almost nothing.
Profiles must give slow signals a max_age_s comfortably above SWEEP_EVERY_S.
"""
from __future__ import annotations

from .signals import SignalStore

FAST_PACKETS = 12
FAST_EVERY_S = 1.0
SWEEP_EVERY_S = 20.0
SWEEP_FOR_S = 1.5
BUS_IDLE_S = 5.0


class CanReader:
    def __init__(self, messaging, store: SignalStore, bus: int) -> None:
        self._messaging = messaging
        self._store = store
        self._bus = bus
        self._wanted = store.addresses
        # Not conflated: the sweep needs every packet in its window.
        self._sock = messaging.sub_sock("can", conflate=False)
        self._sweep_until: float | None = None
        self._next_sweep: float | None = None
        self._last_fast: float | None = None
        self.last_frame_mono: float | None = None
        self.packets_seen = 0
        self.packets_parsed = 0

    def poll(self, now: float) -> None:
        """Drain everything queued since the last call and parse a sample of it."""
        packets = self._messaging.drain_sock_raw(self._sock)
        if not packets:
            return
        self.packets_seen += len(packets)
        was_active = self.bus_active(now)

        if self._next_sweep is None or now >= self._next_sweep:
            self._start_sweep(now)
        sweeping = self._sweep_until is not None and now < self._sweep_until
        if sweeping:
            selected = packets
        elif self._last_fast is None or now - self._last_fast >= FAST_EVERY_S:
            selected = packets[-FAST_PACKETS:]
        else:
            return
        self._last_fast = now

        frames = self._parse(selected, now)
        if frames and not was_active and not sweeping:
            # The bus just woke up.
            self._start_sweep(now)

    def _start_sweep(self, now: float) -> None:
        self._sweep_until = now + SWEEP_FOR_S
        self._next_sweep = now + SWEEP_EVERY_S

    def _parse(self, packets, now: float) -> int:
        """Decode the newest frame of each wanted address. Returns frames seen on our bus."""
        latest: dict[int, bytes] = {}
        frames = 0
        for raw in packets:
            event = self._messaging.log_from_bytes(raw)
            for frame in event.can:
                if frame.src != self._bus:
                    continue
                frames += 1
                address = frame.address
                if address in self._wanted:
                    latest[address] = frame.dat
        self.packets_parsed += len(packets)
        if frames:
            self.last_frame_mono = now
        for address, data in latest.items():
            self._store.ingest(address, bytes(data), now)
        return frames

    def bus_active(self, now: float, within_s: float = BUS_IDLE_S) -> bool:
        return self.last_frame_mono is not None and now - self.last_frame_mono <= within_s
