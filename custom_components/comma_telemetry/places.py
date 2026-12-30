"""Names the places where drives start and end, when the user turns that on.

It asks a Nominatim server, by default the one of the OpenStreetMap Foundation. That one
runs on donated hardware and has a usage policy, which this module has to keep to:
https://operations.osmfoundation.org/policies/nominatim/

- One request at a time and at most four a minute, the limit for work that repeats. All
  config entries share it.
- The hub saves every answer, so no position is asked about twice.
- The user can enter another server, without an update of this integration.
- Whatever shows a name also shows ATTRIBUTION.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from aiohttp import ClientError, ClientTimeout
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

ATTRIBUTION = "© OpenStreetMap contributors"
ATTRIBUTION_URL = "https://www.openstreetmap.org/copyright"

USER_AGENT = "comma-telemetry (Home Assistant integration)"
TIMEOUT = ClientTimeout(total=30)
SECONDS_BETWEEN_REQUESTS = 15.0
# Major and minor streets, rather than single buildings.
ZOOM = 17
# What Nominatim calls the town depends on the country and the place. The first one wins.
TOWN_KEYS = ("city", "town", "village", "hamlet", "municipality", "county", "state")

type Position = tuple[float, float]


class PlaceLookupError(Exception):
    """The server gave no usable answer. Never says which position it was about."""


class _Turns:
    """Lets one request through at a time, with a pause after each."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._next = 0.0

    @asynccontextmanager
    async def turn(self) -> AsyncIterator[None]:
        async with self._lock:
            await asyncio.sleep(max(0.0, self._next - time.monotonic()))
            try:
                yield
            finally:
                self._next = time.monotonic() + SECONDS_BETWEEN_REQUESTS


# Not in the config entry, so that it also holds across entries and reloads.
_TURNS: HassKey[_Turns] = HassKey(f"{DOMAIN}_place_lookup_turns")


def drive_position(drive: dict[str, Any], which: str) -> Position | None:
    """Where the drive's "start" or "end" was, if the agent knew."""
    latitude, longitude = drive.get(f"{which}_latitude"), drive.get(f"{which}_longitude")
    for value in (latitude, longitude):
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return None
    return float(latitude), float(longitude)


def place_key(position: Position) -> str:
    """What a place is saved under. 4 decimals are about 10 m."""
    return f"{position[0]:.4f},{position[1]:.4f}"


def key_position(key: str) -> Position:
    latitude, longitude = key.split(",")
    return float(latitude), float(longitude)


def place_name(address: dict[str, str]) -> str:
    """The road and the town, as far as the address has them."""
    town = next((address[key] for key in TOWN_KEYS if address.get(key)), None)
    return ", ".join(part for part in (address.get("road"), town) if part)


class PlaceLookup:
    def __init__(self, hass: HomeAssistant, server: str) -> None:
        self._hass = hass
        self._url = f"{server.rstrip('/')}/reverse"
        self.last_error: str | None = None

    async def async_name(self, position: Position) -> str:
        """Name of the place, or an empty string if the map has nothing there."""
        async with self._hass.data.setdefault(_TURNS, _Turns()).turn():
            try:
                name = await self._async_ask(position)
            except PlaceLookupError as err:
                self.last_error = str(err)
                _LOGGER.warning("Could not look up where a drive started or ended: %s", err)
                raise
        self.last_error = None
        return name

    async def _async_ask(self, position: Position) -> str:
        latitude, longitude = place_key(position).split(",")
        try:
            async with async_get_clientsession(self._hass).get(
                self._url,
                params={
                    "format": "jsonv2", "layer": "address", "zoom": str(ZOOM), "lat": latitude, "lon": longitude,
                },
                headers={"User-Agent": USER_AGENT, "Accept-Language": self._hass.config.language},
                timeout=TIMEOUT,
            ) as response:
                if response.status != 200:
                    raise PlaceLookupError(f"the server answered HTTP {response.status}")
                body = await response.json(content_type=None)
        except (ClientError, TimeoutError, ValueError) as err:
            # Only the kind of error, because its text can hold the URL and so the position.
            raise PlaceLookupError(type(err).__name__) from None
        if isinstance(body, dict):
            if isinstance(address := body.get("address"), dict):
                return place_name(address)
            if body.get("error") == "Unable to geocode":  # at sea, for example
                return ""
        raise PlaceLookupError("the answer is not from a Nominatim server")
