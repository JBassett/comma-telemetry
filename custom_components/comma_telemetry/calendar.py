"""Calendar of every drive the comma reported."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.components.zone import async_active_zone
from homeassistant.const import UnitOfLength
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import DistanceConverter

from . import CommaTelemetryConfigEntry
from .catalog import COMMA
from .entity import HubEntity
from .hub import TelemetryHub


async def async_setup_entry(
    hass: HomeAssistant, entry: CommaTelemetryConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([DrivesCalendar(entry.runtime_data)])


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


def _map_links(drive: dict[str, Any]) -> list[str]:
    """Google Maps links, as bare URLs because Home Assistant shows a description as plain text.

    https://developers.google.com/maps/documentation/urls/get-started
    """
    # Fixed point, as a coordinate near 0 would otherwise get an exponent. 5 decimals are about 1 m.
    points = {
        which: f"{position[0]:.5f}%2C{position[1]:.5f}"
        for which in ("start", "end")
        if (position := _coordinates(drive, which)) is not None
    }
    links = [
        f"{which.capitalize()}: https://www.google.com/maps/search/?api=1&query={point}"
        for which, point in points.items()
    ]
    if len(points) == 2:
        links.append(
            "Directions: https://www.google.com/maps/dir/?api=1"
            f"&origin={points['start']}&destination={points['end']}&travelmode=driving"
        )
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

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        events = []
        for drive in self.hub.drives.values():
            start, end = _time(_number(drive, "start_ts")), _time(_number(drive, "end_ts"))
            if start is None or end is None or start >= end:
                continue
            if start < end_date and end > start_date:
                events.append(self._event(drive, start, end))
        return sorted(events, key=lambda event: event.start)

    def _event(self, drive: dict[str, Any], start: datetime, end: datetime) -> CalendarEvent:
        origin, _ = self._place(drive, "start")
        destination, location = self._place(drive, "end")
        if origin and destination:
            title = f"{origin} → {destination}"
        elif destination:
            title = f"Drive to {destination}"
        elif origin:
            title = f"Drive from {origin}"
        else:
            title = "Drive"
        return CalendarEvent(
            start=start,
            end=end,
            summary=f"{title} ({self._distance(drive['distance_km'])})",
            description=self._description(drive),
            location=location,
            uid=str(drive["id"]),
        )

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
        # The hub only accepts drives that have these.
        distance, duration = drive["distance_km"], drive["duration_s"]
        speed_unit = "mph" if self._miles else "km/h"
        lines = [f"Distance: {self._distance(distance)}", f"Duration: {_duration(duration)}"]

        speeds = []
        if duration > 0:
            speeds.append(f"{self._convert(distance / duration * 3600):.0f} {speed_unit} average")
        if (top := _number(drive, "max_speed_kph")) is not None:
            speeds.append(f"{self._convert(top):.0f} {speed_unit} max")
        if speeds:
            lines.append(f"Speed: {', '.join(speeds)}")

        if (energy := _number(drive, "energy_used_kwh")) is not None:
            if energy > 0:
                efficiency = f"{self._convert(distance) / energy:.2f} {'mi' if self._miles else 'km'}/kWh"
                lines.append(f"Energy used: {energy:.1f} kWh ({efficiency})")
            elif energy < 0:
                # More went into the battery than came out, so there is no efficiency to show.
                lines.append(f"Energy gained: {-energy:.1f} kWh")
        soc_start, soc_end = _number(drive, "soc_start"), _number(drive, "soc_end")
        if soc_start is not None and soc_end is not None:
            lines.append(f"Battery: {soc_start:.1f} % → {soc_end:.1f} %")

        if distance > 0:
            lines.append(f"Engaged: {min(100.0, 100.0 * drive['engaged_km'] / distance):.0f} % of the distance")
        lines.append(f"Disengagements: {drive['disengagements']:.0f}")
        if (overrides := _number(drive, "steering_overrides")) is not None:
            lines.append(f"Steering overrides: {overrides:.0f}")
        if links := _map_links(drive):
            lines += ["", *links]
        return "\n".join(lines)
