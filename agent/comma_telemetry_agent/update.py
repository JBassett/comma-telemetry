"""Installs a newer release of the agent when Home Assistant asks for one.

Home Assistant's reply to a post can name a version. It cannot carry code:
the agent downloads that release from this project's GitHub repository, and
only if it is newer than the one running. It waits until openpilot is
offroad, runs the new version's own check on the device, and then switches.

Everything stays in the agent's folder, /data/comma-telemetry:

    comma_telemetry_agent/ ...     what deploy.sh installed. Never changed here.
    releases/<version>/            releases installed from Home Assistant
    current -> releases/<version>  the one run.sh starts. Missing: the one above.
    trial                          there from the switch until the new version
                                   has reached Home Assistant. Holds what
                                   `current` pointed to, so run.sh can go back.
    update.json                    the request behind the trial, so whichever
                                   version starts next can say how it went
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import zlib
from pathlib import Path, PurePosixPath

from . import __version__

log = logging.getLogger(__name__)

ARCHIVE_URL = "https://github.com/JBassett/comma-telemetry/archive/refs/tags/v{version}.tar.gz"
MAX_ARCHIVE_BYTES = 20 * 1024 * 1024
MAX_UNPACKED_BYTES = 50 * 1024 * 1024
# (connect, read) seconds
DOWNLOAD_TIMEOUT = (10.0, 30.0)
# The check itself runs for 12 s and may then wait up to 18 s for Home Assistant.
CHECK_TIMEOUT_S = 120.0

# run.sh sets this. An older run.sh cannot start a release or go back from one.
RUNNER_ENV = "COMMA_TELEMETRY_RUNS_RELEASES"

WAITING = "waiting"
INSTALLING = "installing"
FAILED = "failed"

_VERSION = re.compile(r"(\d{1,5})\.(\d{1,5})\.(\d{1,5})", re.ASCII)
_DECLARED_VERSION = re.compile(r'^__version__ = "([^"]+)"$', re.MULTILINE)


class UpdateError(Exception):
    """Why an update was not installed, in words for the Home Assistant user."""


def parse_version(text) -> tuple[int, ...] | None:
    match = _VERSION.fullmatch(text) if isinstance(text, str) else None
    return tuple(int(part) for part in match.groups()) if match else None


def download(version: str, dest: Path) -> None:
    import requests  # ships with openpilot's Python environment

    try:
        with requests.get(ARCHIVE_URL.format(version=version), stream=True, timeout=DOWNLOAD_TIMEOUT) as response:
            if response.status_code == 404:
                raise UpdateError(f"GitHub has no release {version}.")
            if response.status_code != 200:
                raise UpdateError(f"GitHub answered HTTP {response.status_code}.")
            size = 0
            with dest.open("wb") as out:
                for chunk in response.iter_content(65536):
                    size += len(chunk)
                    if size > MAX_ARCHIVE_BYTES:
                        raise UpdateError("The download is larger than a release should be.")
                    out.write(chunk)
    except requests.RequestException as err:
        raise UpdateError(f"The download from GitHub failed ({type(err).__name__}).") from err


def unpack(archive: Path, dest: Path) -> None:
    """Unpack the files in the archive's agent/ folder, and nothing else."""
    size = 0
    try:
        with tarfile.open(archive, "r:gz") as tar:
            for member in tar:
                # <repository>-<version>/agent/<path>
                parts = PurePosixPath(member.name).parts
                if len(parts) < 3 or parts[1] != "agent" or not member.isfile():
                    continue
                size += member.size
                if size > MAX_UNPACKED_BYTES:
                    raise UpdateError("The release is larger than it should be.")
                # The filter refuses paths that lead outside dest.
                tar.extract(member.replace(name=str(PurePosixPath(*parts[2:]))), dest, filter="data")
    except (tarfile.TarError, zlib.error, EOFError) as err:
        raise UpdateError(f"The download is damaged ({type(err).__name__}).") from err


def declared_version(release: Path) -> str | None:
    try:
        text = (release / "comma_telemetry_agent" / "__init__.py").read_text(encoding="utf-8")
    except OSError:
        return None
    match = _DECLARED_VERSION.search(text)
    return match.group(1) if match else None


def check_release(release: Path, home: Path) -> None:
    """Run the new version's own check, with this device's config and openpilot."""
    env = dict(os.environ)
    env["COMMA_TELEMETRY_HOME"] = str(home)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(release), env.get("PYTHONPATH"))))
    try:
        result = subprocess.run(
            [sys.executable, "-m", "comma_telemetry_agent", "--check"],
            cwd=release,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=CHECK_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired as err:
        raise UpdateError("The new version's check did not finish.") from err
    if result.returncode != 0:
        log.warning("the new version failed its check:\n%s", result.stdout[-4000:])
        raise UpdateError(
            f"The new version failed its check on the comma (exit code {result.returncode}). "
            "The output is in the agent's log."
        )


class Updater:
    """Follows one update request at a time.

    handle_reply runs on the sender thread and only stores what it was told.
    Downloading and checking run on their own thread. Everything else runs in
    step, on the main loop.
    """

    def __init__(self, home: str | Path, code_dir: str | Path, enabled: bool, download=download,
                 check=check_release) -> None:
        self._home = Path(home)
        self._code_dir = Path(code_dir)
        self._download = download
        self._check = check
        self.enabled = enabled
        # True once a new version is in place and this process should exit.
        self.restart = False

        self._reached = False
        self._settled = False
        self._wanted: tuple[str, str] | None = None
        self._status: dict[str, str] | None = None
        self._thread: threading.Thread | None = None
        self._problem: str | None = None
        self._read_last_attempt()

    @property
    def _trial(self) -> Path:
        return self._home / "trial"

    @property
    def _pending(self) -> Path:
        return self._home / "update.json"

    @property
    def _releases(self) -> Path:
        return self._home / "releases"

    # --- called from the sender thread -----------------------------------

    def handle_reply(self, reply: dict) -> None:
        if reply.get("ok") is True:
            self._reached = True
        update = reply.get("update")
        if isinstance(update, dict) and isinstance(update.get("id"), str) and isinstance(update.get("version"), str):
            self._wanted = (update["id"], update["version"])
        else:
            self._wanted = None

    # --- called from the main loop ---------------------------------------

    def report(self) -> dict:
        """What to tell Home Assistant, for the message's `agent` object."""
        report: dict = {"can_update": self.enabled}
        if self._status is not None:
            report["update"] = dict(self._status)
        return report

    def step(self, parked: bool) -> None:
        if self._reached and not self._settled:
            self._settle()
        if not self.enabled or self.restart:
            return
        if self._thread is not None:
            self._finish(parked)
            return

        wanted = self._wanted
        if wanted is None:
            if self._status is not None and self._status["state"] == WAITING:
                self._status = None       # Home Assistant withdrew the request
            return
        request_id, version = wanted
        if self._status is not None and self._status["id"] == request_id and self._status["state"] == FAILED:
            return                        # Home Assistant has not read the result yet
        requested, running = parse_version(version), parse_version(__version__)
        if requested is None:
            self._set_status(request_id, version, FAILED, "The requested version is not a version number.")
        elif running is not None and requested <= running:
            self._set_status(request_id, version, FAILED, f"The comma already runs version {__version__}.")
        elif not parked:
            self._set_status(request_id, version, WAITING)
        else:
            self._set_status(request_id, version, INSTALLING)
            self._problem = None
            self._thread = threading.Thread(target=self._prepare, args=(version,), name="agent-update", daemon=True)
            self._thread.start()

    # --- steps of an update ----------------------------------------------

    def _set_status(self, request_id: str, version: str, state: str, error: str | None = None) -> None:
        status = {"id": request_id, "version": version, "state": state}
        if error:
            status["error"] = error
        if status != self._status:
            log.info("update to %s: %s%s", version[:20], state, f" ({error})" if error else "")
        self._status = status

    def _prepare(self, version: str) -> None:
        """Download, unpack and check a release. Runs on its own thread."""
        release = self._releases / version
        archive = self._releases / "download.tar.gz"
        try:
            shutil.rmtree(release, ignore_errors=True)
            release.mkdir(parents=True)
            self._download(version, archive)
            unpack(archive, release)
            found = declared_version(release)
            if found != version:
                raise UpdateError(f"The release says it is version {found}, not {version}.")
            self._check(release, self._home)
        except UpdateError as err:
            self._problem = str(err)
        except Exception as err:
            log.exception("could not prepare the update")
            self._problem = f"The comma could not prepare the update ({type(err).__name__})."
        finally:
            archive.unlink(missing_ok=True)

    def _finish(self, parked: bool) -> None:
        """Act on the result of _prepare, once there is one."""
        assert self._thread is not None and self._status is not None
        if self._thread.is_alive():
            return
        request_id, version = self._status["id"], self._status["version"]
        if self._problem is None:
            if not parked:
                return                    # the car was started meanwhile
            try:
                self._switch(request_id, version)
            except OSError as err:
                log.exception("could not switch to the new version")
                self._problem = f"The comma could not switch to the new version ({type(err).__name__})."
        self._thread = None
        if self._problem is not None:
            shutil.rmtree(self._releases / version, ignore_errors=True)
            self._set_status(request_id, version, FAILED, self._problem)

    def _switch(self, request_id: str, version: str) -> None:
        current = self._home / "current"
        before = os.readlink(current) if current.is_symlink() else ""
        link = self._home / "current.new"
        try:
            link.unlink(missing_ok=True)
            link.symlink_to(Path("releases") / version)
            self._write(self._pending, json.dumps({"id": request_id, "version": version}))
            self._write(self._trial, before)
            # The comma can lose power at any time. Get the new files onto disk
            # before anything points to them.
            os.sync()
            os.replace(link, current)
        except OSError:
            for path in (link, self._pending, self._trial):
                path.unlink(missing_ok=True)
            raise
        log.info("switched to version %s; restarting", version)
        self.restart = True

    def _settle(self) -> None:
        """This version has reached Home Assistant. Keep it and drop the rest."""
        self._settled = True
        try:
            if self._trial.exists():
                log.info("version %s reached Home Assistant; keeping it", __version__)
            self._trial.unlink(missing_ok=True)
            self._pending.unlink(missing_ok=True)
            if self._releases.is_dir():
                for path in self._releases.iterdir():
                    if path.is_dir() and path.resolve() != self._code_dir.resolve():
                        shutil.rmtree(path, ignore_errors=True)
        except OSError as err:
            log.warning("could not clean up after an update: %s", err)

    def _read_last_attempt(self) -> None:
        """If the last update was undone, remember to report it."""
        try:
            pending = json.loads(self._pending.read_text(encoding="utf-8"))
            request_id, version = str(pending["id"]), str(pending["version"])
        except (OSError, ValueError, KeyError, TypeError):
            return
        if version != __version__:
            self._set_status(
                request_id, version, FAILED,
                f"Version {version} did not reach Home Assistant after it started, "
                f"so the comma went back to {__version__}.",
            )

    @staticmethod
    def _write(path: Path, text: str) -> None:
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
