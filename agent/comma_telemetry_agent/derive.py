"""Fields derived from other fields. Pure logic.

These are inferences from physics, not signals the car reports:

- `hv_battery.power` is pack voltage times pack current.
- `charging.active` is true when the car is parked and current flows into
  the pack. Regeneration cannot happen at a standstill in park, so current
  into the pack means a charger is supplying it.
- `charging.dc_fast` is true when charging power is above what the onboard
  AC charger can deliver, or when the car is sending a DC current limit.
  It stays true until charging stops, because DC power tapers at the end.

One field is taken away instead of added. A car can keep an estimate of how
long a charge would take while it is not plugged in. `charging.time_to_full`
is only reported for a charge that is under way.
"""
from __future__ import annotations

from .profile import EvParams

Fields = dict[str, "float | str | bool"]


class EvDeriver:
    def __init__(self, params: EvParams | None = None) -> None:
        self.params = params or EvParams()
        self._dc_latched = False

    def apply(self, fields: Fields) -> None:
        """Add derived fields in place. Missing inputs mean missing outputs."""
        self._derive(fields)

        plugged_in = fields.get("charging.plugged_in")
        under_way = plugged_in if isinstance(plugged_in, bool) else fields.get("charging.active")
        if under_way is not True:
            fields.pop("charging.time_to_full", None)

    def _derive(self, fields: Fields) -> None:
        voltage = fields.get("hv_battery.voltage")
        current = fields.get("hv_battery.current")

        power = None
        if isinstance(voltage, (int, float)) and isinstance(current, (int, float)):
            # Positive current is discharge, so positive power is discharge.
            power = voltage * current / 1000.0
            fields.setdefault("hv_battery.power", power)

        if not isinstance(current, (int, float)):
            self._dc_latched = False
            return

        gear = fields.get("vehicle.gear")
        speed = fields.get("vehicle.speed")
        if gear is not None:
            parked = gear == "park"
        elif isinstance(speed, (int, float)):
            parked = speed < 0.5
        else:
            # No way to tell parked from regenerating. Say nothing.
            self._dc_latched = False
            return

        charging = parked and current < -self.params.charging_current_threshold_a
        fields.setdefault("charging.active", charging)

        if not charging:
            self._dc_latched = False
        else:
            dc_limit = fields.get("charging.dc_current_limit")
            over_power = power is not None and -power > self.params.dc_power_threshold_kw
            if over_power or (isinstance(dc_limit, (int, float)) and dc_limit > 0):
                self._dc_latched = True
        fields.setdefault("charging.dc_fast", self._dc_latched)
