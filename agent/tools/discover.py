#!/usr/bin/env python3
"""Check which telemetry signals are on the CAN bus of the car you are in.

Run on the comma over SSH, with openpilot running:

    cd /data/comma-telemetry
    PYTHONPATH=/data/openpilot python3 tools/discover.py --seconds 120

Listen only. It subscribes to the `can` service and sends nothing.

Useful runs:
  - Ignition on, parked. Confirms presence and plausible values.
  - A short drive with --raw, to compare against another source afterwards.
  - Ignition off and plugged in, to learn whether the bus stays awake while
    charging.

The --report and --raw files hold everything the car broadcast, which can
include its position and identifying numbers. Treat them as private.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import os
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from comma_telemetry_agent import compat  # noqa: E402
from comma_telemetry_agent.census import Census, format_report  # noqa: E402
from comma_telemetry_agent.profile import find_profile, load_profile  # noqa: E402
from comma_telemetry_agent.rawlog import RawLog  # noqa: E402

DEFAULT_PROFILE = "FORD_F_150_LIGHTNING_MK1"

# pandad reports frames the panda itself sent or forwarded as bus 128 and up.
# They repeat traffic that is already counted on the real buses.
ECHO_BUS_FIRST = 128


def pick_profile(arg: str | None, profiles_dir: Path):
    if arg and Path(arg).is_file():
        return load_profile(arg)
    wanted = arg
    if wanted is None:
        try:
            wanted, _brand = compat.read_car_identity(compat.params())
        except compat.OpenpilotUnavailable:
            wanted = None
    profile = find_profile(profiles_dir, wanted or DEFAULT_PROFILE)
    if profile is None:
        raise SystemExit(f"No profile for {wanted!r} in {profiles_dir}. Pass --profile.")
    return profile


def prepare_output(path: str | None) -> None:
    """Create the folder an output file goes in, and check it can be written.

    Done before listening, so a long run cannot end with nowhere to put its
    result.
    """
    if not path:
        return
    folder = Path(path).expanduser().resolve().parent
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as err:
        raise SystemExit(f"Cannot create {folder} for {path}: {err}") from err
    if not os.access(folder, os.W_OK):
        raise SystemExit(f"Cannot write to {folder}, so {path} would be lost. Choose another place.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seconds", type=float, default=60.0, help="how long to listen (default 60)")
    parser.add_argument("--profile", help="profile name or path to a .toml (default: this car's fingerprint)")
    parser.add_argument("--bus", type=int, help="CAN bus to check (default: the profile's bus)")
    parser.add_argument("--report", help="write the full result, including every address seen, to this JSON file")
    parser.add_argument("--csv", help="log decoded signals once a second to this CSV file")
    parser.add_argument(
        "--raw",
        help="log raw frames from the checked bus to this CSV file, thinned to changes (name it .gz to compress)",
    )
    args = parser.parse_args()
    for output in (args.report, args.csv, args.raw):
        prepare_output(output)

    # A diagnostic tool must never compete with openpilot for the CPU.
    try:
        os.nice(19)
    except OSError:
        pass

    # Finish and write the files when the process is told to stop or its
    # terminal goes away, the same as for Ctrl-C. A signal that is already
    # ignored stays ignored: that is how nohup keeps a run alive after the SSH
    # session drops.
    def stop(_signum, _frame):
        raise KeyboardInterrupt

    for name in ("SIGTERM", "SIGHUP"):
        number = getattr(signal, name, None)
        if number is not None and signal.getsignal(number) is not signal.SIG_IGN:
            signal.signal(number, stop)

    profiles_dir = Path(__file__).resolve().parent.parent / "profiles"
    profile = pick_profile(args.profile, profiles_dir)
    bus = profile.bus if args.bus is None else args.bus
    census = Census(profile.dbc, bus, profile)

    try:
        messaging = compat.messaging()
    except compat.OpenpilotUnavailable as err:
        print(f"Cannot import openpilot. Run this on the comma through tools/discover.sh.\n  {err}", file=sys.stderr)
        return 1
    sock = messaging.sub_sock("can", conflate=False)

    csv_file = csv_writer = None
    columns = sorted(census.current_values())
    if args.csv:
        csv_file = open(args.csv, "w", newline="", encoding="utf-8")
        csv_writer = csv.writer(csv_file)
        csv_writer.writerow(["unix_time", *columns])

    raw_file = raw_log = None
    if args.raw:
        if args.raw.endswith(".gz"):
            raw_file = gzip.open(args.raw, "wt", compresslevel=1, encoding="ascii")
        else:
            raw_file = open(args.raw, "w", encoding="ascii")
        raw_log = RawLog(raw_file.write)

    print(f"Profile {profile.key}, bus {bus}. Listening for {args.seconds:.0f} s ...", flush=True)
    stopped_early = False
    started = time.monotonic()
    cpu_started = time.process_time()
    next_row = started + 1.0
    packets = 0
    echoes = 0
    try:
        while (now := time.monotonic()) - started < args.seconds:
            for raw in messaging.drain_sock_raw(sock):
                packets += 1
                event = messaging.log_from_bytes(raw)
                # The time pandad logged the packet, for a finer time base than this loop's.
                logged = getattr(event, "logMonoTime", 0) / 1e9 or now
                for frame in event.can:
                    if frame.src >= ECHO_BUS_FIRST:
                        echoes += 1
                        continue
                    data = bytes(frame.dat)
                    census.add(frame.src, frame.address, data, now)
                    if raw_log is not None and frame.src == bus:
                        raw_log.add(frame.src, frame.address, data, logged)
            if csv_writer is not None and now >= next_row:
                values = census.current_values()
                csv_writer.writerow([f"{time.time():.1f}", *("" if values[c] is None else values[c] for c in columns)])
                next_row += 1.0
            time.sleep(0.1)
    except KeyboardInterrupt:
        stopped_early = True
    finally:
        if csv_file is not None:
            csv_file.close()
        if raw_file is not None:
            raw_file.close()

    elapsed = time.monotonic() - started
    cpu = time.process_time() - cpu_started
    report = census.report()
    report["profile"] = profile.key
    report["seconds"] = round(elapsed, 1)
    report["can_packets"] = packets
    report["echo_frames_skipped"] = echoes
    report["cpu_fraction_of_one_core"] = round(cpu / elapsed, 4) if elapsed else None
    # Write the report before printing, in case the terminal is already gone.
    if args.report:
        Path(args.report).write_text(json.dumps(report, indent=1), encoding="utf-8")

    if stopped_early:
        print("stopped early")
    print()
    print(format_report(report))
    print()
    for bus_id, frames in report["frames_per_bus"].items():
        print(f"bus {bus_id}: {frames} frames, {frames / elapsed:.0f} per second")
    if echoes:
        print(f"{echoes} more frames were the panda's own copies of frames it sent or forwarded. Not counted.")
    print(f"{packets} can packets in {elapsed:.0f} s. This script used {100 * cpu / elapsed:.1f}% of one core.")
    print("It decodes every frame. The agent samples, so it uses less; see its Agent CPU usage sensor.")
    if packets == 0:
        print("No can packets at all: is openpilot (pandad) running?")
    if args.report:
        print(f"Full report written to {args.report}")
    if args.csv:
        print(f"Samples written to {args.csv}")
    if raw_log is not None:
        size_kb = Path(args.raw).stat().st_size / 1024
        print(f"{raw_log.lines} raw frames written to {args.raw} ({size_kb:.0f} KB)")
    if args.report or args.raw:
        print("These files can hold the car's position and identifying numbers. Treat them as private.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
