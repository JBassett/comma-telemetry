"""Posts messages to Home Assistant from a background thread.

Two kinds of message:

- Telemetry is sent newest-first. If a post is slow, older snapshots are
  dropped, because only the latest state matters.
- Durable messages (drive summaries) are written to an outbox directory and
  retried until Home Assistant accepts them.

The main loop never waits on the network.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)

MAX_OUTBOX_FILES = 200
BACKOFF_START_S = 2.0
BACKOFF_MAX_S = 60.0
# (connect, read) seconds
TIMEOUT = (4.0, 6.0)


def _requests_session():
    import requests  # ships with openpilot's Python environment

    return requests.Session()


class Sender(threading.Thread):
    def __init__(self, url: str, outbox_dir: str | Path, session_factory=None, on_reply=None) -> None:
        super().__init__(name="telemetry-sender", daemon=True)
        self._url = url
        self._outbox = Path(outbox_dir)
        self._outbox.mkdir(parents=True, exist_ok=True)
        self._session_factory = session_factory or _requests_session
        # Called on the sender thread with each JSON object Home Assistant answers with.
        self._on_reply = on_reply
        self._session = None
        self._latest: dict | None = None
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop_event = threading.Event()
        self._backoff = 0.0
        self.last_success: float | None = None
        self.failures = 0

    # --- called from the main loop -------------------------------------

    def submit_latest(self, message: dict) -> None:
        with self._lock:
            self._latest = message
        self._wake.set()

    def enqueue_durable(self, message: dict) -> None:
        name = f"{int(time.time() * 1000):015d}.json"
        tmp = self._outbox / (name + ".tmp")
        tmp.write_text(json.dumps(message), encoding="utf-8")
        tmp.rename(self._outbox / name)
        self._trim_outbox()
        self._wake.set()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake.set()

    # --- sender thread --------------------------------------------------

    def run(self) -> None:
        while not self._stop_event.is_set():
            self._wake.wait(timeout=self._backoff or 30.0)
            self._wake.clear()
            if self._stop_event.is_set():
                break
            if self.flush_once():
                self._backoff = 0.0
            else:
                self._backoff = min(max(self._backoff * 2, BACKOFF_START_S), BACKOFF_MAX_S)

    def flush_once(self) -> bool:
        """Send what is pending. Returns False if a post failed."""
        with self._lock:
            message, self._latest = self._latest, None
        if message is not None and not self._post(message):
            return False
        for path in sorted(self._outbox.glob("*.json")):
            try:
                queued = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                log.warning("dropping unreadable outbox file %s", path.name)
                path.unlink(missing_ok=True)
                continue
            if not self._post(queued):
                return False
            path.unlink(missing_ok=True)
        return True

    def _post(self, message: dict) -> bool:
        try:
            response = self._get_session().post(self._url, json=message, timeout=TIMEOUT)
            ok = 200 <= response.status_code < 300
            if not ok:
                log.warning("webhook returned HTTP %s", response.status_code)
        except Exception as err:
            log.warning("webhook post failed: %s", type(err).__name__)
            # A broken connection can poison a pooled session. Start clean.
            self._session = None
            ok = False
        if ok:
            self.last_success = time.time()
            self.failures = 0
            self._read_reply(response)
        else:
            self.failures += 1
        return ok

    def _read_reply(self, response) -> None:
        if self._on_reply is None:
            return
        try:
            reply = response.json()
        except ValueError:                # Home Assistant answers unknown webhooks with an empty body
            return
        if isinstance(reply, dict):
            self._on_reply(reply)

    def _get_session(self):
        if self._session is None:
            self._session = self._session_factory()
        return self._session

    def _trim_outbox(self) -> None:
        files = sorted(self._outbox.glob("*.json"))
        for path in files[:-MAX_OUTBOX_FILES]:
            path.unlink(missing_ok=True)
