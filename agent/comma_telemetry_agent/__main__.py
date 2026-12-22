"""Entry point: python3 -m comma_telemetry_agent

With --check it runs in the foreground for a few seconds, prints what it
found, posts one message to Home Assistant and exits. See check.py.
"""
from __future__ import annotations

import argparse
import dataclasses
import logging
import logging.handlers
import os
import signal
import sys
import time
from pathlib import Path

from . import __version__, compat
from .agent import Agent
from .check import Recorder, format_result, run_check
from .config import Config, ConfigError, load_config
from .transport import Sender
from .update import RUNNER_ENV, Updater

log = logging.getLogger("comma_telemetry_agent")

IMPORT_RETRY_S = 15.0


def code_dir() -> Path:
    """The version that is running: the agent's folder, or one in releases/."""
    return Path(__file__).resolve().parent.parent


def base_dir() -> Path:
    """The agent's folder, which holds config.json, the log and the outbox."""
    override = os.environ.get("COMMA_TELEMETRY_HOME")
    return Path(override) if override else code_dir()


def setup_logging(base: Path) -> None:
    log_dir = base / "log"
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(log_dir / "agent.log", maxBytes=512_000, backupCount=2)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])


def check_main(base: Path, args: argparse.Namespace) -> int:
    """Exit codes: 0 passed, 1 openpilot missing, 2 bad config, 3 no telemetry, 4 Home Assistant did not accept."""
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")

    config_path = base / "config.json"
    if config_path.exists():
        try:
            config = load_config(config_path)
        except ConfigError as err:
            print(err, file=sys.stderr)
            return 2
    else:
        config = Config(webhook_url="")
    if args.url:
        if not args.url.startswith(("https://", "http://")):
            print("--url must be an http(s) URL", file=sys.stderr)
            return 2
        config = dataclasses.replace(config, webhook_url=args.url)

    try:
        messaging = compat.messaging()
        services = compat.service_names()
        params = compat.params()
    except compat.OpenpilotUnavailable as err:
        print(f"Cannot import openpilot. Run this on the comma through tools/check.sh.\n  {err}", file=sys.stderr)
        return 1

    try:
        os.nice(19)
    except OSError:
        pass

    recorder = Recorder()
    agent = Agent(
        config=config,
        profiles_dir=code_dir() / "profiles",
        messaging=messaging,
        available_services=services,
        sender=recorder,
        params=params,
        read_param=compat.read_param,
        read_car_identity=compat.read_car_identity,
        state_path=base / "state.json",
    )
    print(f"Checking for {args.seconds:.0f} s ...", flush=True)
    result = run_check(agent, recorder, args.seconds, url=config.webhook_url or None)
    print(format_result(result))
    if result.message is None:
        return 3
    return 0 if result.ok else 4


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="comma_telemetry_agent", description=__doc__)
    parser.add_argument("--check", action="store_true", help="run briefly in the foreground, report, and exit")
    parser.add_argument("--url", help="with --check: test this webhook URL instead of the one in config.json")
    parser.add_argument("--seconds", type=float, default=12.0, help="with --check: how long to run (default 12)")
    args = parser.parse_args(argv)

    base = base_dir()
    if args.check:
        return check_main(base, args)
    if args.url:
        parser.error("--url only applies with --check")
    setup_logging(base)
    disabled = base / "disabled"
    if disabled.exists():
        log.info("disabled file present; exiting")
        return 0

    try:
        config = load_config(base / "config.json")
    except ConfigError as err:
        log.error("%s", err)
        print(err, file=sys.stderr)
        return 2

    stopping = False

    def request_stop(_signum, _frame) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    try:
        os.nice(19)
    except OSError:
        pass

    # openpilot's package links are created by its launch script, so they may
    # not exist yet right after boot or an update.
    attempts = 0
    while True:
        try:
            messaging = compat.messaging()
            services = compat.service_names()
            params = compat.params()
            break
        except compat.OpenpilotUnavailable as err:
            if attempts % 20 == 0:
                log.warning("openpilot is not importable yet: %s", err)
            attempts += 1
            if stopping or disabled.exists():
                return 0
            time.sleep(IMPORT_RETRY_S)

    updater = Updater(base, code_dir(), enabled=config.allow_updates and os.environ.get(RUNNER_ENV) == "1")
    sender = Sender(config.webhook_url, base / "outbox", on_reply=updater.handle_reply)
    sender.start()

    agent = Agent(
        config=config,
        profiles_dir=code_dir() / "profiles",
        messaging=messaging,
        available_services=services,
        sender=sender,
        params=params,
        read_param=compat.read_param,
        read_car_identity=compat.read_car_identity,
        state_path=base / "state.json",
        updater=updater,
    )
    log.info("comma-telemetry agent %s started", __version__)
    agent.run(lambda: stopping or updater.restart or disabled.exists())
    sender.stop()
    log.info("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
