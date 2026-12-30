"""Calendar of every drive the comma reported."""
from __future__ import annotations

from datetime import datetime
from typing import Any

import voluptuous as vol
from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components import websocket_api
from homeassistant.components.calendar import DOMAIN as CALENDAR_DOMAIN
from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.components.calendar.const import DATA_COMPONENT
from homeassistant.components.zone import async_active_zone
from homeassistant.const import UnitOfLength
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import DistanceConverter

from . import CommaTelemetryConfigEntry
from .catalog import COMMA
from .const import DOMAIN
from .entity import HubEntity
from .hub import TelemetryHub


async def async_setup_entry(
    hass: HomeAssistant, entry: CommaTelemetryConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    websocket_api.async_register_command(hass, websocket_latest_drives)
    async_add_entities([DrivesCalendar(entry.runtime_data)])


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/latest_drives",
    vol.Required("entity_id"): cv.entity_domain(CALENDAR_DOMAIN),
    vol.Required("limit"): vol.All(int, vol.Range(min=1)),
})
@callback
def websocket_latest_drives(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Send the newest drives to the latest drives card."""
    entity_id = msg["entity_id"]
    if not connection.user.permissions.check_entity(entity_id, POLICY_READ):
        raise Unauthorized(entity_id=entity_id)
    entity = hass.data[DATA_COMPONENT].get_entity(entity_id)
    if not isinstance(entity, DrivesCalendar):
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, f"{entity_id} is not a drives calendar")
        return
    connection.send_result(msg["id"], entity.latest_drives(msg["limit"]))


def _number(drive: dict[str, Any], key: str) -> float | None:
    value = drive.get(key)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _time(timestamp: float | None) -> datetime | None:
    if timestamp is None:
        return None
    try:
        return dt_util.as_local(dt_util.utc_from_timestamp(int(timestamp)))
    except (OverflowError, ValueError, OSError):  # not a time any calendar can show
        return None


def _duration(seconds: float) -> str:
    hours, minutes = divmod(round(seconds / 60), 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


def _coordinates(drive: dict[str, Any], which: str) -> tuple[float, float] | None:
    """Where the drive's "start" or "end" was, if the agent knew."""
    latitude, longitude = _number(drive, f"{which}_latitude"), _number(drive, f"{which}_longitude")
    return None if latitude is None or longitude is None else (latitude, longitude)


def _map_links(drive: dict[str, Any]) -> list[tuple[str, str]]:
    """Name and URL of each Google Maps link.

    https://developers.google.com/maps/documentation/urls/get-started
    """
    # Fixed point, as a coordinate near 0 would otherwise get an exponent. 5 decimals are about 1 m.
    points = {
        which: f"{position[0]:.5f}%2C{position[1]:.5f}"
        for which in ("start", "end")
        if (position := _coordinates(drive, which)) is not None
    }
    links = [
        (which.capitalize(), f"https://www.google.com/maps/search/?api=1&query={point}")
        for which, point in points.items()
    ]
    if len(points) == 2:
        links.append((
            "Directions",
            "https://www.google.com/maps/dir/?api=1"
            f"&origin={points['start']}&destination={points['end']}&travelmode=driving",
        ))
    return links


class DrivesCalendar(HubEntity, CalendarEntity):
    """One event per drive, read only.

    A drive is only known once it is over, so there is never a current or
    upcoming event and the state is always off.
    """

    _attr_name = "Drives"
    _attr_icon = "mdi:road-variant"
    _signal = "drives"

    def __init__(self, hub: TelemetryHub) -> None:
        super().__init__(hub, COMMA, "drives")

    @property
    def event(self) -> CalendarEvent | None:
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        # The state is always off, so without this nothing would change when a drive
        # arrives. The latest drives card loads its drives again when it does.
        return {"drives": len(self.hub.drives)}

    def _drives(self) -> list[tuple[datetime, datetime, dict[str, Any]]]:
        """Start, end and summary of every drive that has usable times, oldest first."""
        drives = []
        for drive in self.hub.drives.values():
            start, end = _time(_number(drive, "start_ts")), _time(_number(drive, "end_ts"))
            if start is not None and end is not None and start < end:
                drives.append((start, end, drive))
        return sorted(drives, key=lambda item: item[0])

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        return [
            self._event(drive, start, end)
            for start, end, drive in self._drives()
            if start < end_date and end > start_date
        ]

    def latest_drives(self, limit: int) -> dict[str, Any]:
        """The newest drives as the drives card shows them, and how many there are in all."""
        drives = self._drives()
        return {
            "total": len(drives),
            "drives": [
                {
                    "id": str(drive["id"]),
                    "title": self._title(drive),
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "distance": self._distance(drive["distance_km"]),
                    "duration": _duration(drive["duration_s"]),
                    "details": [{"name": name, "value": value} for name, value in self._details(drive)],
                    "links": [{"name": name, "url": url} for name, url in _map_links(drive)],
                }
                for start, end, drive in reversed(drives[-limit:])
            ],
        }

    def _event(self, drive: dict[str, Any], start: datetime, end: datetime) -> CalendarEvent:
        return CalendarEvent(
            start=start,
            end=end,
            summary=f"{self._title(drive)} ({self._distance(drive['distance_km'])})",
            description=self._description(drive),
            location=self._place(drive, "end")[1],
            uid=str(drive["id"]),
        )

    def _title(self, drive: dict[str, Any]) -> str:
        origin, destination = self._place(drive, "start")[0], self._place(drive, "end")[0]
        if origin and destination:
            return f"{origin} → {destination}"
        if destination:
            return f"Drive to {destination}"
        if origin:
            return f"Drive from {origin}"
        return "Drive"

    def _place(self, drive: dict[str, Any], which: str) -> tuple[str | None, str | None]:
        """The zone at one end of the drive, and that or the coordinates as its location.

        Looked up when shown, so a zone added later also names earlier drives.
        """
        if (position := _coordinates(drive, which)) is None:
            return None, None
        latitude, longitude = position
        if (zone := async_active_zone(self.hass, latitude, longitude)) is not None:
            return zone.name, zone.name
        return None, f"{latitude}, {longitude}"

    @property
    def _miles(self) -> bool:
        return self.hass.config.units.length_unit == UnitOfLength.MILES

    def _convert(self, kilometers: float) -> float:
        if not self._miles:
            return kilometers
        return DistanceConverter.convert(kilometers, UnitOfLength.KILOMETERS, UnitOfLength.MILES)

    def _distance(self, kilometers: float) -> str:
        return f"{self._convert(kilometers):.1f} {'mi' if self._miles else 'km'}"

    def _description(self, drive: dict[str, Any]) -> str:
        facts = [
            ("Distance", self._distance(drive["distance_km"])),
            ("Duration", _duration(drive["duration_s"])),
            *self._details(drive),
        ]
        lines = [f"{name}: {value}" for name, value in facts]
        if links := _map_links(drive):
            # Bare URLs, because Home Assistant shows a description as plain text.
            lines += ["", *(f"{name}: {url}" for name, url in links)]
        return "\n".join(lines)

    def _details(self, drive: dict[str, Any]) -> list[tuple[str, str]]:
        """Name and value of what there is to say about a drive besides its distance and duration."""
        # The hub only accepts drives that have these.
        distance, duration = drive["distance_km"], drive["duration_s"]
        speed_unit = "mph" if self._miles else "km/h"
        details = []

        speeds = []
        if duration > 0:
            speeds.append(f"{self._convert(distance / duration * 3600):.0f} {speed_unit} average")
        if (top := _number(drive, "max_speed_kph")) is not None:
            speeds.append(f"{self._convert(top):.0f} {speed_unit} max")
        if speeds:
            details.append(("Speed", ", ".join(speeds)))

        if (energy := _number(drive, "energy_used_kwh")) is not None:
            if energy > 0:
                efficiency = f"{self._convert(distance) / energy:.2f} {'mi' if self._miles else 'km'}/kWh"
                details.append(("Energy used", f"{energy:.1f} kWh ({efficiency})"))
            elif energy < 0:
                # More went into the battery than came out, so there is no efficiency to show.
                details.append(("Energy gained", f"{-energy:.1f} kWh"))
        soc_start, soc_end = _number(drive, "soc_start"), _number(drive, "soc_end")
        if soc_start is not None and soc_end is not None:
            details.append(("Battery", f"{soc_start:.1f} % → {soc_end:.1f} %"))

        if distance > 0:
            engaged = min(100.0, 100.0 * drive["engaged_km"] / distance)
            details.append(("Engaged", f"{engaged:.0f} % of the distance"))
        details.append(("Disengagements", f"{drive['disengagements']:.0f}"))
        if (overrides := _number(drive, "steering_overrides")) is not None:
            details.append(("Steering overrides", f"{overrides:.0f}"))
        return details
