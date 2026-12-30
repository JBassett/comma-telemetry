"""Receives agent messages and holds the state the entities show."""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import datetime
from typing import Any

from aiohttp import web
from awesomeversion import AwesomeVersion, AwesomeVersionException
from homeassistant.components.zone import async_active_zone
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.location import distance

from .abrp import AbrpExporter
from .catalog import BINARY_SENSOR, COMMA, FIELDS, SENSOR, VEHICLE, FieldSpec
from .const import (
    CONF_ABRP_API_KEY,
    CONF_ABRP_CAR_MODEL,
    CONF_ABRP_ENABLED,
    CONF_ABRP_INTERVAL,
    CONF_ABRP_TOKEN,
    CONF_PLACES_ENABLED,
    CONF_PLACES_SERVER,
    DEFAULT_ABRP_INTERVAL,
    DEFAULT_PLACES_SERVER,
    DEVICE_MODELS,
    DOMAIN,
    MAX_PAYLOAD_BYTES,
    ONLINE_TIMEOUT_S,
    SCHEMA_VERSION,
)
from .places import PlaceLookup, PlaceLookupError, Position, drive_position, key_position, place_key

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
MAX_DRIVE_IDS = 100
MAX_UNKNOWN_KEYS = 100
MAX_STATUS_LENGTH = 200
# GPS puts the same parking space somewhere else each time, so places this close share a name.
SAME_PLACE_M = 50

TOTAL_KEYS = (
    "drives",
    "distance_km",
    "engaged_km",
    "drive_time_h",
    "engaged_time_h",
    "disengagements",
    "energy_used_kwh",
)

_DRIVE_REQUIRED = ("duration_s", "distance_km", "engaged_s", "engaged_km", "disengagements")


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_newer(version: str, than: str) -> bool:
    try:
        return AwesomeVersion(version) > than
    except AwesomeVersionException:
        return version != than


def _valid(spec: FieldSpec, value: Any) -> bool:
    if spec.platform == BINARY_SENSOR:
        return isinstance(value, bool)
    if spec.platform == SENSOR and spec.options is not None:
        return isinstance(value, str)
    return _is_number(value)


class TelemetryHub:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.values: dict[str, Any] = {}
        self.known_keys: set[str] = set()
        self.unknown_keys: set[str] = set()
        self.device_info: dict[str, Any] = {}
        self.vehicle_info: dict[str, Any] = {}
        self.agent_version: str | None = None
        # Whether that agent installs updates requested here. Agents up to 0.1.2 do not.
        self.agent_can_update = False
        # What the agent last said about an update: id, version, state and maybe error.
        self.agent_update: dict[str, str] = {}
        # The update the user asked for, until the agent runs it or reports a failure.
        self.update_request: dict[str, str] | None = None
        # The version of this integration, and so of the agent that belongs with it.
        self.release: str | None = None
        self.last_seen: datetime | None = None
        self.online = False
        self.last_drive: dict[str, Any] | None = None
        # Every drive received, by ID. Kept for good, unlike the recorder's history.
        self.drives: dict[str, dict[str, Any]] = {}
        # Names of starts and ends that were looked up, by place_key. Empty if there is none.
        self.places: dict[str, str] = {}
        self.totals: dict[str, float] = dict.fromkeys(TOTAL_KEYS, 0.0)
        # Drive IDs already counted, oldest first, with each drive's end time (None if unknown).
        self._drives_seen: dict[str, float | None] = {}
        # Device registry IDs of the comma and the vehicle, set by async_register_devices.
        self._device_ids: dict[str, str] = {}
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        # In a file of its own, because it grows and the other one is saved more often.
        self._drives_store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}.drives")
        self._offline_timer: CALLBACK_TYPE | None = None

        self.signal_update = f"{DOMAIN}_{entry.entry_id}_update"
        self.signal_new_fields = f"{DOMAIN}_{entry.entry_id}_new_fields"
        self.signal_status = f"{DOMAIN}_{entry.entry_id}_status"
        self.signal_drives = f"{DOMAIN}_{entry.entry_id}_drives"

        self.abrp: AbrpExporter | None = None
        options = entry.options
        if options.get(CONF_ABRP_ENABLED) and options.get(CONF_ABRP_TOKEN) and options.get(CONF_ABRP_API_KEY):
            self.abrp = AbrpExporter(
                async_get_clientsession(hass),
                options[CONF_ABRP_TOKEN],
                options[CONF_ABRP_API_KEY],
                options.get(CONF_ABRP_CAR_MODEL),
                float(options.get(CONF_ABRP_INTERVAL, DEFAULT_ABRP_INTERVAL)),
            )
        self.place_lookup: PlaceLookup | None = None
        self._naming: asyncio.Task[None] | None = None
        if options.get(CONF_PLACES_ENABLED):
            self.place_lookup = PlaceLookup(hass, options.get(CONF_PLACES_SERVER) or DEFAULT_PLACES_SERVER)

    # --- persistence -----------------------------------------------------

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self.known_keys = {key for key in data.get("known_keys", []) if key in FIELDS}
        stored_totals = data.get("totals", {})
        for key in TOTAL_KEYS:
            if _is_number(stored_totals.get(key)):
                self.totals[key] = float(stored_totals[key])
        ends = data.get("drive_ends")
        ends = ends if isinstance(ends, dict) else {}
        for item in data.get("drive_ids", [])[-MAX_DRIVE_IDS:]:
            end = ends.get(str(item))
            self._drives_seen[str(item)] = float(end) if _is_number(end) else None
        last_drive = data.get("last_drive")
        self.last_drive = last_drive if isinstance(last_drive, dict) else None
        saved = await self._drives_store.async_load()
        if saved is not None:
            self.drives = {str(drive["id"]): drive for drive in saved["drives"]}
            self.places = saved.get("places", {})
        elif self.last_drive is not None and self.last_drive.get("id"):
            # Versions up to 0.2.1 kept only the last drive. Start with that one.
            self.drives = {str(self.last_drive["id"]): self.last_drive}
        self.device_info = data.get("device_info", {}) or {}
        self.vehicle_info = data.get("vehicle_info", {}) or {}
        # The comma is usually off when Home Assistant restarts after an update, so
        # what the agent runs has to be known without hearing from it.
        agent = data.get("agent")
        if isinstance(agent, dict) and isinstance(agent.get("version"), str):
            self.agent_version = agent["version"]
            self.agent_can_update = agent.get("can_update") is True
        request = data.get("update_request")
        # A request for another version is out of date: this integration has been updated since.
        if isinstance(request, dict) and request.get("version") == self.release and request.get("id"):
            self.update_request = {"id": str(request["id"]), "version": request["version"]}

    @callback
    def _data_to_save(self) -> dict[str, Any]:
        return {
            "known_keys": sorted(self.known_keys),
            "totals": self.totals,
            "drive_ids": list(self._drives_seen),
            "drive_ends": {key: end for key, end in self._drives_seen.items() if end is not None},
            "last_drive": self.last_drive,
            "device_info": self.device_info,
            "vehicle_info": self.vehicle_info,
            "agent": {"version": self.agent_version, "can_update": self.agent_can_update},
            "update_request": self.update_request,
        }

    async def _async_save_drives(self) -> None:
        await self._drives_store.async_save({"drives": list(self.drives.values()), "places": self.places})

    async def async_remove_store(self) -> None:
        await self._store.async_remove()
        await self._drives_store.async_remove()

    @callback
    def async_shutdown(self) -> None:
        if self._offline_timer is not None:
            self._offline_timer()
            self._offline_timer = None

    # --- webhook ---------------------------------------------------------

    async def async_handle_webhook(self, hass: HomeAssistant, webhook_id: str, request: web.Request) -> web.Response:
        try:
            body = await request.read()
        except Exception:  # client went away mid-request
            return web.Response(status=400)
        if len(body) > MAX_PAYLOAD_BYTES:
            return web.Response(status=413)
        try:
            message = json.loads(body)
        except ValueError:
            return web.json_response({"error": "invalid JSON"}, status=400)
        if not isinstance(message, dict) or message.get("schema") != SCHEMA_VERSION:
            return web.json_response({"error": "unsupported schema"}, status=400)

        kind = message.get("type")
        if kind == "telemetry":
            fields = message.get("fields")
            if not isinstance(fields, dict):
                return web.json_response({"error": "fields missing"}, status=400)
            self._seen(message)
            self._handle_telemetry(fields)
        elif kind == "drive_summary":
            drive = message.get("drive")
            if not isinstance(drive, dict) or not all(_is_number(drive.get(key)) for key in _DRIVE_REQUIRED):
                return web.json_response({"error": "drive missing or incomplete"}, status=400)
            self._seen(message)
            await self._async_handle_drive(drive)
        else:
            return web.json_response({"error": "unknown type"}, status=400)
        reply: dict[str, Any] = {"ok": True}
        if self.update_request is not None:
            reply["update"] = self.update_request
        return web.json_response(reply)

    @callback
    def _seen(self, message: dict[str, Any]) -> None:
        self.last_seen = dt_util.utcnow()
        was_online = self.online
        self.online = True
        if self._offline_timer is not None:
            self._offline_timer()
        self._offline_timer = async_call_later(self.hass, ONLINE_TIMEOUT_S, self._went_offline)

        changed = False
        for attr, key in (("device_info", "device"), ("vehicle_info", "vehicle")):
            incoming = message.get(key)
            if isinstance(incoming, dict):
                cleaned = {k: v for k, v in incoming.items() if isinstance(k, str) and isinstance(v, str)}
                if cleaned and cleaned != getattr(self, attr):
                    setattr(self, attr, cleaned)
                    changed = True
        if changed:
            self._update_device_registry()
        # Drive summaries wait on the comma until they are accepted, so one can come from
        # an agent that has been replaced since.
        agent = message.get("agent")
        if message.get("type") == "telemetry" and isinstance(agent, dict) and self._note_agent(agent):
            changed = True
        if changed:
            self._store.async_delay_save(self._data_to_save, 10)
        if changed or not was_online:
            async_dispatcher_send(self.hass, self.signal_status)

    @callback
    def _note_agent(self, agent: dict[str, Any]) -> bool:
        """Take in what the agent says about itself. Returns True if anything changed."""
        # A check can run a version that is only being tried out.
        if not isinstance(agent.get("version"), str) or agent.get("check") is True:
            return False
        before = (self.agent_version, self.agent_can_update, self.agent_update, self.update_request)

        self.agent_version = agent["version"]
        self.agent_can_update = agent.get("can_update") is True
        update = agent.get("update")
        self.agent_update = {
            key: update[key][:MAX_STATUS_LENGTH]
            for key in ("id", "version", "state", "error")
            if isinstance(update, dict) and isinstance(update.get(key), str)
        }

        request = self.update_request
        if request is not None:
            failed = self.agent_update.get("state") == "failed" and self.agent_update.get("id") == request["id"]
            if failed:
                _LOGGER.warning(
                    "The comma did not update its agent to %s: %s",
                    request["version"],
                    self.agent_update.get("error", "no reason given"),
                )
            if failed or not self.agent_can_update or not _is_newer(request["version"], self.agent_version):
                self.update_request = None
        return before != (self.agent_version, self.agent_can_update, self.agent_update, self.update_request)

    async def async_request_agent_update(self) -> None:
        """Ask for the agent that belongs with this integration, in the reply to its next post."""
        assert self.release is not None
        self.update_request = {"id": uuid.uuid4().hex, "version": self.release}
        await self._store.async_save(self._data_to_save())
        async_dispatcher_send(self.hass, self.signal_status)

    @callback
    def _went_offline(self, _now: datetime) -> None:
        self._offline_timer = None
        self.online = False
        async_dispatcher_send(self.hass, self.signal_status)

    @callback
    def _handle_telemetry(self, fields: dict[str, Any]) -> None:
        new_keys: list[str] = []
        accepted: dict[str, Any] = {}
        for key, value in fields.items():
            spec = FIELDS.get(key)
            if spec is None:
                if len(self.unknown_keys) < MAX_UNKNOWN_KEYS and isinstance(key, str):
                    self.unknown_keys.add(key)
                continue
            if not _valid(spec, value):
                continue
            accepted[key] = value
            if key not in self.known_keys:
                self.known_keys.add(key)
                new_keys.append(key)
        self.values.update(accepted)

        if new_keys:
            self._store.async_delay_save(self._data_to_save, 10)
            async_dispatcher_send(self.hass, self.signal_new_fields, new_keys)
        async_dispatcher_send(self.hass, self.signal_update)

        if self.abrp is not None and self.abrp.due():
            # Only what this message carried. Retained values may be stale.
            self.entry.async_create_background_task(
                self.hass, self._async_send_abrp(accepted), name=f"{DOMAIN}_abrp_send"
            )

    async def _async_send_abrp(self, fields: dict[str, Any]) -> None:
        assert self.abrp is not None
        await self.abrp.async_send(fields)
        async_dispatcher_send(self.hass, self.signal_status)

    async def _async_handle_drive(self, drive: dict[str, Any]) -> None:
        drive_id = str(drive.get("id", ""))
        if not drive_id:
            return
        end_ts = float(drive["end_ts"]) if _is_number(drive.get("end_ts")) else None
        if drive_id in self._drives_seen:
            # A retry resends the same summary. A different end time means a second
            # drive arrived with an ID already used, as agent 0.1.0 can send.
            seen_end = self._drives_seen[drive_id]
            if seen_end is not None and end_ts is not None and seen_end != end_ts:
                _LOGGER.warning(
                    "Ignored a drive summary because its ID %s was already used by another drive. "
                    "Update the agent on the comma so each drive gets its own ID",
                    drive_id,
                )
            return
        self._drives_seen[drive_id] = end_ts
        while len(self._drives_seen) > MAX_DRIVE_IDS:
            del self._drives_seen[next(iter(self._drives_seen))]

        self.totals["drives"] += 1
        self.totals["distance_km"] += max(drive["distance_km"], 0.0)
        self.totals["engaged_km"] += max(drive["engaged_km"], 0.0)
        self.totals["drive_time_h"] += max(drive["duration_s"], 0.0) / 3600
        self.totals["engaged_time_h"] += max(drive["engaged_s"], 0.0) / 3600
        self.totals["disengagements"] += max(int(drive["disengagements"]), 0)
        energy = drive.get("energy_used_kwh")
        if _is_number(energy) and energy > 0:
            self.totals["energy_used_kwh"] += energy

        self.last_drive = drive
        self.drives[drive_id] = drive
        # The agent deletes its copy once this message is accepted, so save before replying.
        # The drives go first: if Home Assistant stops in between, the agent sends the
        # drive again, and it replaces itself here and is counted once in the totals.
        await self._async_save_drives()
        await self._store.async_save(self._data_to_save())
        async_dispatcher_send(self.hass, self.signal_update)
        async_dispatcher_send(self.hass, self.signal_drives)
        self.async_name_places()

    # --- place names -----------------------------------------------------

    @callback
    def async_name_places(self) -> None:
        """Look up the starts and ends without a name in the background, if the user wants that."""
        if self.place_lookup is None or (self._naming is not None and not self._naming.done()):
            return
        self._naming = self.entry.async_create_background_task(
            self.hass, self._async_name_places(self.place_lookup), name=f"{DOMAIN}_name_places"
        )

    async def _async_name_places(self, lookup: PlaceLookup) -> None:
        # Looks for the next one each time, so a drive that arrives meanwhile goes first.
        while (position := self._next_unnamed()) is not None:
            if (name := self._name_nearby(position)) is None:
                try:
                    name = await lookup.async_name(position)
                except PlaceLookupError:
                    return  # Don't insist. The next drive or restart starts this again.
            self.places[place_key(position)] = name
            await self._async_save_drives()
            async_dispatcher_send(self.hass, self.signal_drives)

    def _next_unnamed(self) -> Position | None:
        """The most recent start or end that is in no zone and hasn't been looked up."""
        for drive in reversed(self.drives.values()):
            for which in ("end", "start"):
                position = drive_position(drive, which)
                if (
                    position is not None
                    and -90 <= position[0] <= 90
                    and -180 <= position[1] <= 180
                    and place_key(position) not in self.places
                    and async_active_zone(self.hass, *position) is None
                ):
                    return position
        return None

    def _name_nearby(self, position: Position) -> str | None:
        """The name of the nearest place looked up before, if that is as good as the same place."""
        nearby = [
            (meters, name)
            for key, name in self.places.items()
            if (meters := distance(*position, *key_position(key))) is not None and meters <= SAME_PLACE_M
        ]
        return min(nearby)[1] if nearby else None

    # --- devices ---------------------------------------------------------

    def identifiers(self, device: str) -> set[tuple[str, str]]:
        return {(DOMAIN, f"{self.entry.entry_id}_{device}")}

    def device_fields(self, device: str) -> dict[str, Any]:
        """Name, maker, model and software of one device, as plain values."""
        if device == COMMA:
            info = self.device_info
            software = " ".join(str(info[k]) for k in ("fork", "branch", "version") if info.get(k))
            return {
                "name": self.entry.title,
                "manufacturer": "comma.ai",
                "model": DEVICE_MODELS.get(info.get("type", ""), info.get("type")),
                "sw_version": software or None,
                "serial_number": info.get("id"),
            }
        info = self.vehicle_info
        brand = info.get("brand")
        return {
            "name": info.get("name") or f"{self.entry.title} vehicle",
            "manufacturer": brand.title() if isinstance(brand, str) else None,
            "model": info.get("fingerprint"),
        }

    def device_registry_info(self, device: str) -> dr.DeviceInfo:
        # No via_device: Home Assistant deprecated it, and it raises when the UI adds an
        # entity again, such as after an entity ID rename. async_register_devices links
        # the vehicle to the comma instead.
        return dr.DeviceInfo(identifiers=self.identifiers(device), **self.device_fields(device))

    @callback
    def async_register_devices(self) -> None:
        """Create both devices and link the vehicle to the comma. Run before the platforms."""
        registry = dr.async_get(self.hass)
        for device in (COMMA, VEHICLE):
            entry = registry.async_get_or_create(
                config_entry_id=self.entry.entry_id,
                identifiers=self.identifiers(device),
                **self.device_fields(device),
            )
            self._device_ids[device] = entry.id
        registry.async_update_device(self._device_ids[VEHICLE], via_device_id=self._device_ids[COMMA])

    @callback
    def _update_device_registry(self) -> None:
        registry = dr.async_get(self.hass)
        for device, device_id in self._device_ids.items():
            if registry.async_get(device_id) is not None:
                registry.async_update_device(device_id, **self.device_fields(device))
