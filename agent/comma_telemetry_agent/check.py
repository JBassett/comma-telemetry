"""A short run of the agent in the foreground, to see that it works.

    python3 -m comma_telemetry_agent --check [--url URL] [--seconds 12]

It builds telemetry the same way the installed agent does, prints what it
found, and posts one message to Home Assistant to learn whether the webhook
accepts it. Without a URL it posts nothing. install.sh runs this before it
adds the boot hook, so a broken setup never starts at boot.

Like the agent, it only listens to openpilot.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

# (connect, read) seconds. More patient than the agent: this runs once.
TIMEOUT = (8.0, 10.0)

# The printout tends to get pasted into chats and issues.
HIDDEN_FIELDS = ("location.latitude", "location.longitude")


class Recorder:
    """Stands in for the Sender and keeps what the agent would have sent."""

    def __init__(self) -> None:
        self.telemetry: list[dict] = []
        self.durable: list[dict] = []

    def submit_latest(self, message: dict) -> None:
        self.telemetry.append(message)

    def enqueue_durable(self, message: dict) -> None:
        self.durable.append(message)


@dataclass
class PostResult:
    accepted: bool
    detail: str


@dataclass
class CheckResult:
    message: dict | None
    messages_built: int
    cpu_percent: float | None
    profile_name: str | None
    post: PostResult | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.message is not None and (self.post is None or self.post.accepted)


def _requests_session():
    import requests  # ships with openpilot's Python environment

    return requests.Session()


def _scrub(text: str, url: str) -> str:
    """Remove the webhook URL, its path and its ID from an error message."""
    path = urlsplit(url).path
    secrets = [url, path, path.rstrip("/").rsplit("/", 1)[-1]]
    for secret in sorted((s for s in secrets if len(s) > 3), key=len, reverse=True):
        text = text.replace(secret, "<webhook>")
    return text


def post_once(url: str, message: dict, session_factory=None) -> PostResult:
    """Post one message and say whether the integration took it.

    The URL is a secret, so it never appears in the result.
    """
    try:
        response = (session_factory or _requests_session)().post(url, json=message, timeout=TIMEOUT)
    except Exception as err:
        return PostResult(False, f"Could not reach Home Assistant ({type(err).__name__}): {_scrub(str(err), url)}")
    if not 200 <= response.status_code < 300:
        return PostResult(False, f"Home Assistant answered HTTP {response.status_code}.")
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict) and body.get("ok") is True:
        return PostResult(True, "Home Assistant accepted the message.")
    return PostResult(
        False,
        "Home Assistant answered, but no Comma Telemetry integration took the message. It answers "
        "this way when the webhook ID in the URL is not one the integration created. Check the URL.",
    )


def run_check(
    agent,
    recorder: Recorder,
    seconds: float,
    url: str | None = None,
    session_factory=None,
    monotonic=time.monotonic,
    process_time=time.process_time,
) -> CheckResult:
    """Run the agent's own loop for a while, then post its newest message once."""
    started = monotonic()
    cpu_started = process_time()
    agent.run(lambda: monotonic() - started >= seconds)
    elapsed = monotonic() - started
    cpu_percent = 100.0 * (process_time() - cpu_started) / elapsed if elapsed > 0 else None

    message = recorder.telemetry[-1] if recorder.telemetry else None
    profile = getattr(agent, "profile", None)
    result = CheckResult(
        message=message,
        messages_built=len(recorder.telemetry),
        cpu_percent=cpu_percent,
        profile_name=profile.name if profile is not None else None,
    )
    if message is None:
        result.notes.append("The agent built no telemetry at all. See the log for errors.")
        return result

    fields = message.get("fields", {})
    vehicle = message.get("vehicle", {})
    if profile is None:
        fingerprint = vehicle.get("fingerprint")
        if fingerprint:
            result.notes.append(f"No vehicle profile for {fingerprint}. Only openpilot and device data will be sent.")
        else:
            result.notes.append(
                "openpilot has not identified a car yet, so no vehicle profile is loaded. "
                "That is normal before the first drive."
            )
    elif not any(key.split(".")[0] in ("hv_battery", "vehicle", "charging", "tires") for key in fields):
        result.notes.append(
            "The profile loaded but no vehicle values arrived. The CAN bus is probably asleep; "
            "they will appear when the car wakes."
        )
    if url:
        # Marked, because this version may be one that is only being tried out.
        marked = {**message, "agent": {**message["agent"], "check": True}}
        result.post = post_once(url, marked, session_factory)
    else:
        result.notes.append("No webhook URL, so nothing was posted.")
    return result


def format_result(result: CheckResult) -> str:
    lines: list[str] = []
    message = result.message
    if message is not None:
        device = message.get("device", {})
        vehicle = message.get("vehicle", {})
        fields = message.get("fields", {})
        lines.append(f"Device:  {device.get('type', 'unknown')}  {device.get('fork', '')}".rstrip())
        lines.append(f"Vehicle: {vehicle.get('fingerprint', 'not identified')}")
        lines.append(f"Profile: {result.profile_name or 'none'}")
        lines.append(f"Fields:  {len(fields)} in the newest of {result.messages_built} messages")
        for key in sorted(fields):
            value = fields[key]
            if key in HIDDEN_FIELDS:
                value = "(present, not shown)"
            lines.append(f"  {key:<32} {round(value, 3) if isinstance(value, float) else value}")
    if result.cpu_percent is not None:
        lines.append(f"The agent used {result.cpu_percent:.1f}% of one core during the check.")
    lines.extend(result.notes)
    if result.post is not None:
        lines.append(result.post.detail)
    lines.append("Check passed." if result.ok else "Check FAILED.")
    return "\n".join(lines)
