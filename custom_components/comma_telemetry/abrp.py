"""Forwards live data to A Better Routeplanner (Iternio Telemetry API)."""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)

ABRP_URL = "https://api.iternio.com/1/tlm/send"
TIMEOUT = ClientTimeout(total=10)

# ABRP name -> (field, digits). Units already match: km/h, kW, V, A, °C, km, kPa.
_DIRECT = {
    "power": ("hv_battery.power", 2),
    "speed": ("vehicle.speed", 1),
    "lat": ("location.latitude", 6),
    "lon": ("location.longitude", 6),
    "elevation": ("location.altitude", 0),
    "heading": ("location.heading", 0),
    "voltage": ("hv_battery.voltage", 1),
    "current": ("hv_battery.current", 1),
    "soe": ("hv_battery.energy_remaining", 2),
    "ext_temp": ("vehicle.outside_temp", 1),
    "cabin_temp": ("vehicle.cabin_temp", 1),
    "odometer": ("vehicle.odometer", 0),
    "est_battery_range": ("vehicle.range_estimated", 0),
    "tire_pressure_fl": ("tires.fl_pressure", 0),
    "tire_pressure_fr": ("tires.fr_pressure", 0),
    "tire_pressure_rl": ("tires.rl_pressure", 0),
    "tire_pressure_rr": ("tires.rr_pressure", 0),
}


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def build_tlm(fields: dict[str, Any], car_model: str | None, utc: int) -> dict[str, Any] | None:
    """Map one telemetry message to an ABRP data point.

    Returns None when the message has no state of charge, because ABRP
    cannot use a point without it.
    """
    soc = _number(fields.get("hv_battery.soc_displayed"))
    if soc is None:
        soc = _number(fields.get("hv_battery.soc"))
    if soc is None:
        return None

    tlm: dict[str, Any] = {"utc": utc, "soc": round(soc, 1)}
    for name, (field, digits) in _DIRECT.items():
        value = _number(fields.get(field))
        if value is not None:
            tlm[name] = round(value, digits) if digits else int(round(value))

    battery_temp = _number(fields.get("hv_battery.temp"))
    if battery_temp is None:
        low = _number(fields.get("hv_battery.cell_temp_min"))
        high = _number(fields.get("hv_battery.cell_temp_max"))
        if low is not None and high is not None:
            battery_temp = (low + high) / 2
    if battery_temp is not None:
        tlm["batt_temp"] = round(battery_temp, 1)

    charging = fields.get("charging.active")
    if isinstance(charging, bool):
        tlm["is_charging"] = int(charging)
        dc_fast = fields.get("charging.dc_fast")
        if charging and isinstance(dc_fast, bool):
            tlm["is_dcfc"] = int(dc_fast)
    gear = fields.get("vehicle.gear")
    if isinstance(gear, str):
        tlm["is_parked"] = int(gear == "park")
    if car_model:
        tlm["car_model"] = car_model
    return tlm


class AbrpExporter:
    def __init__(
        self, session: ClientSession, token: str, api_key: str, car_model: str | None, interval: float
    ) -> None:
        self._session = session
        self._token = token
        self._api_key = api_key
        self._car_model = car_model or None
        self._interval = interval
        self._last_attempt = 0.0
        self._busy = False
        self.last_success: datetime | None = None
        self.last_error: str | None = None
        self.sent = 0

    def due(self) -> bool:
        return not self._busy and time.monotonic() - self._last_attempt >= self._interval

    async def async_send(self, fields: dict[str, Any]) -> bool:
        """Send one point. Uses Home Assistant's clock; the device clock can be wrong after boot."""
        tlm = build_tlm(fields, self._car_model, int(dt_util.utcnow().timestamp()))
        if tlm is None:
            return False
        self._busy = True
        self._last_attempt = time.monotonic()
        try:
            async with self._session.post(
                ABRP_URL,
                data={"token": self._token, "tlm": json.dumps(tlm, separators=(",", ":"))},
                headers={"Authorization": f"APIKEY {self._api_key}"},
                timeout=TIMEOUT,
            ) as response:
                body = await response.json(content_type=None)
                if response.status != 200 or not isinstance(body, dict) or body.get("status") != "ok":
                    self.last_error = f"HTTP {response.status}: {str(body)[:200]}"
                    _LOGGER.warning("ABRP rejected telemetry: %s", self.last_error)
                    return False
        except (ClientError, TimeoutError, ValueError) as err:
            self.last_error = f"{type(err).__name__}: {err}"
            _LOGGER.debug("ABRP send failed: %s", self.last_error)
            return False
        finally:
            self._busy = False
        self.last_success = dt_util.utcnow()
        self.last_error = None
        self.sent += 1
        return True
