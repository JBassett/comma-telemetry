"""Runs tools/discover.py as a real process against a stand-in for openpilot.

These cover behaviour that only shows in a process: where the files go, and
what happens when the terminal goes away during a capture.
"""
import json
import os
import signal
import subprocess
import sys
import time

import pytest

from .helpers import ROOT

TOOL = ROOT / "agent" / "tools" / "discover.py"

# One packet per call: a state-of-charge frame on bus 0, the panda's forwarded
# copy of it on bus 130, and an AutoPi-style reply.
FAKE_MESSAGING = """
import time
from types import SimpleNamespace


def sub_sock(name, conflate=False):
    return name


def drain_sock_raw(sock):
    frames = [
        SimpleNamespace(address=0x24C, dat=bytes.fromhex("4ba07a159e007203"), src=0),
        SimpleNamespace(address=0x24C, dat=bytes.fromhex("4ba07a159e007203"), src=130),
        SimpleNamespace(address=0x768, dat=bytes.fromhex("0462dd052b000000"), src=0),
        SimpleNamespace(address=0x768, dat=bytes.fromhex("0462dd052b000000"), src=130),
    ]
    return [SimpleNamespace(can=frames, logMonoTime=int(time.monotonic() * 1e9))]


def log_from_bytes(raw):
    return raw
"""

pytestmark = pytest.mark.skipif(not hasattr(signal, "SIGHUP"), reason="needs POSIX signals")


@pytest.fixture
def fake_openpilot(tmp_path):
    package = tmp_path / "fake" / "openpilot" / "cereal"
    package.mkdir(parents=True)
    (package.parent / "__init__.py").write_text("")
    (package / "__init__.py").write_text("")
    (package / "messaging.py").write_text(FAKE_MESSAGING)
    return {**os.environ, "PYTHONPATH": str(tmp_path / "fake")}


def start(env, *args, ignore_hangup=False):
    """Start the tool and wait until it is listening."""
    process = subprocess.Popen(
        [sys.executable, str(TOOL), "--profile", "FORD_F_150_LIGHTNING_MK1", *args],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        # What nohup does before it starts a command.
        preexec_fn=(lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN)) if ignore_hangup else None,
    )
    first = process.stdout.readline()
    assert "Listening" in first, first + process.stdout.read()
    return process


def finish(process):
    output, _ = process.communicate(timeout=20)
    return output


def test_output_folders_are_created(fake_openpilot, tmp_path):
    report = tmp_path / "captures" / "deeper" / "on.json"
    raw = tmp_path / "captures" / "raw" / "on.csv.gz"
    process = start(fake_openpilot, "--seconds", "0.3", "--report", str(report), "--raw", str(raw))
    output = finish(process)
    assert process.returncode == 0, output
    assert json.loads(report.read_text())["profile"] == "FORD_F_150_LIGHTNING_MK1"
    assert raw.stat().st_size > 0


def test_an_unwritable_place_fails_before_listening(fake_openpilot, tmp_path):
    blocker = tmp_path / "a-file"
    blocker.write_text("")
    result = subprocess.run(
        [sys.executable, str(TOOL), "--seconds", "30", "--report", str(blocker / "x" / "on.json")],
        env=fake_openpilot, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode != 0
    assert "Cannot create" in result.stderr and "Listening" not in result.stdout


def test_a_run_under_nohup_survives_the_session_dropping(fake_openpilot, tmp_path):
    report = tmp_path / "drive.json"
    process = start(fake_openpilot, "--seconds", "1.5", "--report", str(report), ignore_hangup=True)
    time.sleep(0.3)
    process.send_signal(signal.SIGHUP)
    output = finish(process)
    assert process.returncode == 0, output
    assert "stopped early" not in output
    assert json.loads(report.read_text())["seconds"] >= 1.4


def test_a_hangup_without_nohup_still_writes_the_report(fake_openpilot, tmp_path):
    report = tmp_path / "on.json"
    process = start(fake_openpilot, "--seconds", "30", "--report", str(report))
    time.sleep(0.3)
    process.send_signal(signal.SIGHUP)
    output = finish(process)
    assert process.returncode == 0, output
    assert "stopped early" in output
    assert json.loads(report.read_text())["seconds"] < 10


def test_the_pandas_own_copies_are_not_counted(fake_openpilot, tmp_path):
    report = tmp_path / "on.json"
    process = start(fake_openpilot, "--seconds", "0.3", "--report", str(report))
    output = finish(process)
    result = json.loads(report.read_text())
    assert result["addresses_per_bus"] == {"0": 2}
    assert result["echo_frames_skipped"] > 0
    assert {d["bus"] for d in result["diagnostics"]} == {0}
    assert "panda's own copies" in output
