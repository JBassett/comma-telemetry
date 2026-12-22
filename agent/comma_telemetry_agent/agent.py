"""Main loop of the telemetry agent.

Read only with respect to openpilot and the car: the agent subscribes to
messages and reads params. It publishes nothing, writes no params and never
touches the panda.
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

from . import payload, sources
from .canreader import CanReader
from .config import Config
from .derive import EvDeriver
from .drive import DriveTracker
from .profile import Profile, ProfileError, find_profile
from .signals import SignalStore

log = logging.getLogger(__name__)

LOOP_S = 0.5
IDENTITY_REFRESH_S = 60.0
CPU_WINDOW_S = 30.0

SERVICES = (
    "carState",
    "selfdriveState",
    "carControl",
    "deviceState",
    "peripheralState",
    "gpsLocationExternal",
    "gpsLocation",
    "carParams",
)

# Seconds after which a message no longer counts as current.
MAX_AGE_S = {
    "carState": 2.0,
    "selfdriveState": 2.0,
    "carControl": 2.0,
    "deviceState": 10.0,
    "peripheralState": 10.0,
    "gpsLocationExternal": 5.0,
    "gpsLocation": 5.0,
}

# A change in any of these is sent at once instead of waiting for the interval.
PROMPT_KEYS = ("openpilot.onroad", "openpilot.engaged", "charging.active", "vehicle.gear")


class Latest:
    """Newest message per openpilot service, with the time it arrived."""

    def __init__(self, messaging, services, available) -> None:
        self._messaging = messaging
        self._socks = {
            name: messaging.sub_sock(name, conflate=True) for name in services if name in available
        }
        self._data: dict[str, tuple[object, float]] = {}

    def update(self, now: float) -> None:
        for name, sock in self._socks.items():
            event = self._messaging.recv_one_or_none(sock)
            if event is not None:
                self._data[name] = (getattr(event, name), now)

    def get(self, name: str, now: float, max_age: float | None = None):
        item = self._data.get(name)
        if item is None:
            return None
        if max_age is not None and now - item[1] > max_age:
            return None
        return item[0]


def fork_name(git_remote: str | None) -> str | None:
    """'https://github.com/owner/Repo.git' -> 'owner/Repo'."""
    if not git_remote:
        return None
    name = git_remote.strip().rstrip("/")
    if name.endswith(".git"):
        name = name[:-4]
    for marker in ("github.com/", "github.com:", "gitlab.com/", "gitlab.com:"):
        if marker in name:
            return name.split(marker, 1)[1]
    return name


class Agent:
    def __init__(
        self,
        config: Config,
        profiles_dir: str | Path,
        messaging,
        available_services,
        sender,
        params=None,
        read_param=None,
        read_car_identity=None,
        state_path: str | Path | None = None,
        updater=None,
        monotonic=time.monotonic,
        wall=time.time,
        process_time=time.process_time,
    ) -> None:
        self.config = config
        self._profiles_dir = Path(profiles_dir)
        self._messaging = messaging
        self._sender = sender
        self._params = params
        self._read_param = read_param or (lambda _params, _key: None)
        self._read_car_identity = read_car_identity or (lambda _params: (None, None))
        self._updater = updater
        self._monotonic = monotonic
        self._wall = wall
        self._process_time = process_time
        # (monotonic time, CPU seconds) at the start of the current measuring window
        self._cpu_mark: tuple[float, float] | None = None
        self._cpu_usage: float | None = None

        self.latest = Latest(messaging, SERVICES, set(available_services))
        self.tracker = DriveTracker()
        self.deriver = EvDeriver()
        self.profile: Profile | None = None
        self.store: SignalStore | None = None
        self.can: CanReader | None = None

        self.device: dict = {}
        self.vehicle: dict = {}
        self._fork_fields: dict = {}
        self._last_fix: dict = {}
        self._identity_at: float | None = None
        self._profile_missing_logged: str | None = None
        self._last_sent: float | None = None
        self._last_prompt: dict = {}

        self._state_path = Path(state_path) if state_path else None
        if config.profile:
            # A forced profile works even before openpilot has seen the car.
            self._set_vehicle(config.profile, None)
        else:
            # The car this agent last saw. Lets the profile load at boot,
            # before openpilot has published anything about the car.
            remembered = self._load_state()
            if remembered.get("fingerprint"):
                self._set_vehicle(remembered["fingerprint"], remembered.get("brand"))

    # --- identity and profile -------------------------------------------

    def _refresh_identity(self, now: float) -> None:
        if self._identity_at is not None and now - self._identity_at < IDENTITY_REFRESH_S:
            return
        self._identity_at = now
        read = lambda key: self._read_param(self._params, key)  # noqa: E731

        commit = read("GitCommit")
        self.device.update(
            {
                "id": read("DongleId") or read("HardwareSerial"),
                "fork": fork_name(read("GitRemote")),
                "branch": read("GitBranch"),
                "commit": commit[:10] if isinstance(commit, str) else None,
                "version": read("Version"),
            }
        )
        if self.config.fork_stats:
            self._fork_fields = sources.fork_stats_fields(read("UsageStatsState"))
        if not self.vehicle.get("fingerprint"):
            # Only when nothing better is known. A live carParams message
            # always wins over what the params remember.
            fingerprint, brand = self._read_car_identity(self._params)
            if fingerprint:
                self._set_vehicle(fingerprint, brand)

    def _load_state(self) -> dict:
        if self._state_path is None:
            return {}
        try:
            state = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return state if isinstance(state, dict) else {}

    def _save_state(self) -> None:
        if self._state_path is None:
            return
        state = {"fingerprint": self.vehicle.get("fingerprint"), "brand": self.vehicle.get("brand")}
        try:
            tmp = self._state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(state), encoding="utf-8")
            tmp.rename(self._state_path)
        except OSError as err:
            log.warning("could not save state: %s", err)

    def _set_vehicle(self, fingerprint: str, brand: str | None) -> None:
        if self.vehicle.get("fingerprint") == fingerprint and self.profile is not None:
            return
        is_new = self.vehicle.get("fingerprint") != fingerprint
        if is_new:
            # A different car: drop the previous car's profile and decoder.
            self.profile = self.store = self.can = None
            self.deriver = EvDeriver()
            self.vehicle = {"fingerprint": fingerprint, "brand": brand}
            if not self.config.profile:
                self._save_state()
        elif brand:
            self.vehicle["brand"] = brand
        wanted = self.config.profile or fingerprint
        try:
            profile = find_profile(self._profiles_dir, wanted)
        except ProfileError as err:
            log.error("profile error: %s", err)
            profile = None
        if profile is None:
            if self._profile_missing_logged != wanted:
                log.info("no vehicle profile for %s; sending generic fields only", wanted)
                self._profile_missing_logged = wanted
            return
        self.profile = profile
        self.store = SignalStore(profile)
        self.can = CanReader(self._messaging, self.store, profile.bus)
        self.deriver = EvDeriver(profile.ev)
        self.vehicle.update({"profile": profile.key, "name": profile.name})
        log.info("using vehicle profile %s for %s", profile.key, fingerprint)

    def _check_car_params(self, now: float) -> None:
        car_params = self.latest.get("carParams", now)
        if car_params is None:
            return
        try:
            fingerprint = str(car_params.carFingerprint)
            brand = str(car_params.brand)
        except Exception:
            return
        if fingerprint and fingerprint != self.vehicle.get("fingerprint"):
            self._set_vehicle(fingerprint, brand or None)

    # --- one pass --------------------------------------------------------

    def collect(self, now: float) -> tuple[dict, dict]:
        """Gather every current field. Returns (fields, internal)."""
        fields: dict = {}
        internal: dict = {}

        if self.can is not None and self.store is not None:
            self.can.poll(now)
            fields.update(self.store.fresh(now))

        device_state = self.latest.get("deviceState", now, MAX_AGE_S["deviceState"])
        if device_state is not None:
            fields.update(sources.device_fields(device_state))
            self.device["type"] = sources.device_type(device_state) or self.device.get("type")

        peripheral = self.latest.get("peripheralState", now, MAX_AGE_S["peripheralState"])
        if peripheral is not None:
            fields.update(sources.peripheral_fields(peripheral))

        # openpilot's own car state wins over the profile's CAN decode when
        # it is live, because openpilot validates it.
        car_state = self.latest.get("carState", now, MAX_AGE_S["carState"])
        if car_state is not None:
            fields.update(sources.car_state_fields(car_state))
            internal.update(sources.car_state_internal(car_state))

        selfdrive = self.latest.get("selfdriveState", now, MAX_AGE_S["selfdriveState"])
        if selfdrive is not None:
            car_control = self.latest.get("carControl", now, MAX_AGE_S["carControl"])
            fields.update(sources.selfdrive_fields(selfdrive, car_control))

        for service in ("gpsLocationExternal", "gpsLocation"):
            gps = self.latest.get(service, now, MAX_AGE_S[service])
            if gps is not None:
                location = sources.gps_fields(gps)
                if location:
                    fields.update(location)
                    self._last_fix = location
                    break
        else:
            # GPS stops when the drive ends. Keep sending where that was, because the
            # connection may have been down when the car got there.
            if fields.get("openpilot.onroad") is False:
                fields.update(self._last_fix)

        self.deriver.apply(fields)
        fields.update(self._fork_fields)
        return fields, internal

    def _measure_cpu(self, now: float) -> None:
        """Track this process's own CPU use, as a percentage of one core."""
        cpu = self._process_time()
        if self._cpu_mark is None:
            self._cpu_mark = (now, cpu)
            return
        started, cpu_started = self._cpu_mark
        if now - started >= CPU_WINDOW_S:
            self._cpu_usage = 100.0 * (cpu - cpu_started) / (now - started)
            self._cpu_mark = (now, cpu)

    def _interval(self, fields: dict, now: float) -> float:
        if fields.get("openpilot.onroad") or fields.get("charging.active"):
            if fields.get("device.network_metered"):
                return self.config.interval_metered_s
            return self.config.interval_active_s
        if self.can is not None and self.can.bus_active(now):
            return self.config.interval_idle_s
        return self.config.interval_asleep_s

    def step(self) -> None:
        now = self._monotonic()
        wall = self._wall()

        self.latest.update(now)
        self._refresh_identity(now)
        self._check_car_params(now)

        fields, internal = self.collect(now)
        self._measure_cpu(now)
        if self._cpu_usage is not None:
            fields["agent.cpu_usage"] = self._cpu_usage

        summary = self.tracker.update(wall, now, fields, internal)
        if summary is not None:
            self._sender.enqueue_durable(payload.drive_summary(wall, self.device, self.vehicle, summary))

        about_agent: dict = {}
        if self._updater is not None:
            # Parked means openpilot says so right now. By then the drive that just
            # ended is in the outbox, so a restart loses nothing.
            self._updater.step(parked=fields.get("openpilot.onroad") is False)
            about_agent = self._updater.report()

        prompt = {key: fields.get(key) for key in PROMPT_KEYS}
        prompt["agent.update"] = about_agent.get("update")
        changed = prompt != self._last_prompt
        due = self._last_sent is None or now - self._last_sent >= self._interval(fields, now)
        if due or changed:
            self._sender.submit_latest(payload.telemetry(wall, self.device, self.vehicle, fields, about_agent))
            self._last_sent = now
            self._last_prompt = prompt

    def run(self, should_stop) -> None:
        while not should_stop():
            started = self._monotonic()
            try:
                self.step()
            except Exception:
                log.exception("step failed")
                time.sleep(5.0)
            time.sleep(max(0.0, LOOP_S - (self._monotonic() - started)))
