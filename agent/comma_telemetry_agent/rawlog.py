"""Writes CAN frames to a text file for analysis away from the car.

Used by tools/discover.py. The bus carries thousands of frames a second
and most repeat the frame before, so the log is thinned: a frame is written
when its payload differs from the last one written for that address, and at
most once per interval for each address. Diagnostic frames are always
written, because each one is a single answer. Pure logic.

The file is CSV: seconds since the first frame, bus, address in hex,
payload in hex.
"""
from __future__ import annotations

from collections.abc import Callable

from .census import is_diagnostic

HEADER = "seconds,bus,address,data\n"
DEFAULT_MIN_INTERVAL_S = 0.2


class RawLog:
    def __init__(self, write: Callable[[str], object], min_interval_s: float = DEFAULT_MIN_INTERVAL_S) -> None:
        self._write = write
        self._min_interval_s = min_interval_s
        self._started: float | None = None
        # (bus, address) -> (payload last written, time it was written)
        self._last: dict[tuple[int, int], tuple[bytes, float]] = {}
        self.lines = 0
        write(HEADER)

    def add(self, src: int, address: int, data: bytes, now: float) -> bool:
        """Log one frame if it is worth keeping. Returns True when written."""
        if self._started is None:
            self._started = now
        key = (src, address)
        previous = self._last.get(key)
        if previous is not None and not is_diagnostic(address):
            last_data, last_time = previous
            if data == last_data or now - last_time < self._min_interval_s:
                return False
        self._last[key] = (data, now)
        self._write(f"{now - self._started:.3f},{src},{address:X},{data.hex()}\n")
        self.lines += 1
        return True
