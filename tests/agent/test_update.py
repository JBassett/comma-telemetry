"""Updates requested by Home Assistant: the updater, and run.sh around it."""
import io
import json
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tomllib
from types import SimpleNamespace as NS

import jsonschema
import pytest
from comma_telemetry_agent import __version__, payload, update
from comma_telemetry_agent.update import UpdateError, Updater, parse_version, unpack

from .helpers import ROOT
from .test_agent import SCHEMA, device_state, make

NEW = "99.0.0"
REPLY_SCHEMA = json.loads((ROOT / "schema" / "reply-v1.schema.json").read_text())


def make_archive(path, version=NEW, extra=()):
    """A release archive laid out the way GitHub builds them."""
    top = f"comma-telemetry-{version}"
    files = {
        f"{top}/README.md": b"not for the comma",
        f"{top}/agent/comma_telemetry_agent/__init__.py": f'__version__ = "{version}"\n'.encode(),
        f"{top}/agent/profiles/CAR.toml": b"",
        f"{top}/agent/run.sh": b"#!/bin/sh\n",
        **dict(extra),
    }
    with tarfile.open(path, "w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


def make_updater(home, download=None, check=lambda release, home: None, enabled=True, code_dir=None):
    return Updater(home, code_dir or home, enabled, check=check,
                   download=download or (lambda version, dest: make_archive(dest, version)))


def ask(updater, version=NEW, request_id="r1"):
    reply = {"ok": True, "update": {"id": request_id, "version": version}}
    jsonschema.validate(reply, REPLY_SCHEMA)
    updater.handle_reply(reply)


def finish(updater, parked=True):
    updater._thread.join(timeout=10)
    updater.step(parked=parked)


def report(updater):
    """The agent's report, checked against the schema."""
    agent = updater.report()
    message = payload.telemetry(1.0, {}, {}, {}, agent)
    jsonschema.validate(message, SCHEMA)
    return agent.get("update")


def test_a_requested_release_is_checked_and_switched_to(tmp_path):
    checked = []
    updater = make_updater(tmp_path, check=lambda release, home: checked.append((release, home)))
    ask(updater)
    updater.step(parked=True)
    assert report(updater) == {"id": "r1", "version": NEW, "state": "installing"}
    assert not (tmp_path / "current").exists()               # nothing changes before the check passed
    finish(updater)

    assert updater.restart is True
    release = tmp_path / "releases" / NEW
    assert checked == [(release, tmp_path)]
    assert os.readlink(tmp_path / "current") == f"releases/{NEW}"
    assert (tmp_path / "trial").read_text() == ""            # go back to the version deploy.sh installed
    assert json.loads((tmp_path / "update.json").read_text()) == {"id": "r1", "version": NEW}
    assert sorted(p.name for p in release.iterdir()) == ["comma_telemetry_agent", "profiles", "run.sh"]
    assert [p.name for p in (tmp_path / "releases").iterdir()] == [NEW]      # the download is gone


def test_nothing_happens_without_a_request(tmp_path):
    updater = make_updater(tmp_path)
    updater.handle_reply({"ok": True})
    updater.step(parked=True)
    assert updater.report() == {"can_update": True}
    assert list(tmp_path.iterdir()) == []


def test_it_waits_until_the_car_is_parked(tmp_path):
    updater = make_updater(tmp_path)
    ask(updater)
    updater.step(parked=False)
    assert report(updater)["state"] == "waiting"
    assert updater._thread is None

    updater.handle_reply({"ok": True})                       # withdrawn before the car was parked
    updater.step(parked=True)
    assert report(updater) is None and updater._thread is None

    ask(updater)
    updater.step(parked=True)
    finish(updater, parked=False)                            # the car was started during the check
    assert updater.restart is False and not (tmp_path / "current").exists()
    updater.step(parked=True)
    assert updater.restart is True


@pytest.mark.parametrize("version", [__version__, "0.0.1", "main", "1.2", "1.2.3/../../evil", "v99.0.0", "99.0.0\n"])
def test_only_newer_version_numbers_are_accepted(tmp_path, version):
    def download(_version, _dest):
        raise AssertionError("must not download")

    updater = make_updater(tmp_path, download=download)
    updater.handle_reply({"ok": True, "update": {"id": "r1", "version": version}})
    updater.step(parked=True)
    assert report(updater)["state"] == "failed"
    assert updater._thread is None and list(tmp_path.iterdir()) == []


def _refuse(message):
    def fail(*_args):
        raise UpdateError(message)

    return fail


@pytest.mark.parametrize(
    ("options", "error"),
    [
        ({"download": _refuse("GitHub has no release 99.0.0.")}, "GitHub has no release"),
        ({"check": _refuse("The new version failed its check")}, "failed its check"),
        ({"download": lambda version, dest: dest.write_bytes(b"not an archive")}, "damaged"),
        ({"download": lambda version, dest: make_archive(dest, "98.0.0")}, "says it is version 98.0.0"),
        ({"check": lambda release, home: 1 / 0}, "ZeroDivisionError"),
    ],
)
def test_a_failure_is_reported_once_and_changes_nothing(tmp_path, options, error):
    updater = make_updater(tmp_path, **options)
    ask(updater)
    updater.step(parked=True)
    finish(updater)
    assert updater.restart is False
    assert report(updater)["state"] == "failed" and error in report(updater)["error"]
    assert not (tmp_path / "current").exists() and list((tmp_path / "releases").iterdir()) == []

    updater.step(parked=True)                                # the same request is not tried again
    assert updater._thread is None
    ask(updater, request_id="r2")                            # but a new one is
    updater.step(parked=True)
    assert updater._thread is not None
    finish(updater)


def test_a_failed_switch_leaves_no_trial_behind(tmp_path, monkeypatch):
    updater = make_updater(tmp_path)
    ask(updater)
    updater.step(parked=True)

    def full(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(update.os, "sync", full)
    finish(updater)
    assert updater.restart is False and "could not switch" in report(updater)["error"]
    assert [p.name for p in tmp_path.iterdir()] == ["releases"]


def test_updates_can_be_turned_off(tmp_path):
    updater = make_updater(tmp_path, enabled=False)
    ask(updater)
    updater.step(parked=True)
    assert updater.report() == {"can_update": False}
    assert list(tmp_path.iterdir()) == []


def test_reaching_home_assistant_ends_the_trial_and_drops_old_releases(tmp_path):
    running, old = tmp_path / "releases" / __version__, tmp_path / "releases" / "0.0.1"
    running.mkdir(parents=True)
    old.mkdir()
    (tmp_path / "trial").write_text("releases/0.0.1")
    (tmp_path / "update.json").write_text(json.dumps({"id": "r1", "version": __version__}))
    updater = make_updater(tmp_path, code_dir=running)
    assert updater.report() == {"can_update": True}          # it runs, so there is no failure to report
    updater.step(parked=False)
    assert (tmp_path / "trial").exists()

    updater.handle_reply({"ok": True})
    updater.step(parked=False)
    assert [p.name for p in tmp_path.iterdir()] == ["releases"]
    assert running.is_dir() and not old.exists()


def test_the_version_that_came_back_reports_the_failure(tmp_path):
    (tmp_path / "update.json").write_text(json.dumps({"id": "r1", "version": NEW}))
    updater = make_updater(tmp_path)
    assert report(updater)["id"] == "r1" and report(updater)["state"] == "failed"
    assert f"went back to {__version__}" in report(updater)["error"]
    ask(updater)                                             # Home Assistant has not read that yet
    updater.step(parked=True)
    assert updater._thread is None


@pytest.mark.parametrize("text", ["{nope", "[]", '{"id": "x"}'])
def test_a_corrupt_request_file_is_ignored(tmp_path, text):
    (tmp_path / "update.json").write_text(text)
    assert make_updater(tmp_path).report() == {"can_update": True}


def test_unpack_refuses_paths_outside_the_release(tmp_path):
    archive = tmp_path / "a.tar.gz"
    make_archive(archive, extra=[("x/agent/../../evil", b"!")])
    with pytest.raises(UpdateError):
        unpack(archive, tmp_path / "out" / "release")
    assert not list(tmp_path.rglob("evil"))


def test_downloads_are_limited_and_errors_are_explained(tmp_path, monkeypatch):
    requests = pytest.importorskip("requests")
    urls = []

    class Response:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def iter_content(self, size):
            while True:
                yield bytes(size)

    def get(url, **_kwargs):
        urls.append(url)
        return Response()

    monkeypatch.setattr(requests, "get", get)
    with pytest.raises(UpdateError, match="larger"):
        update.download(NEW, tmp_path / "a")
    assert urls == [f"https://github.com/JBassett/comma-telemetry/archive/refs/tags/v{NEW}.tar.gz"]
    monkeypatch.setattr(Response, "status_code", 404)
    with pytest.raises(UpdateError, match="has no release"):
        update.download(NEW, tmp_path / "a")

    def offline(_url, **_kwargs):
        raise requests.ConnectionError("no route")

    monkeypatch.setattr(requests, "get", offline)
    with pytest.raises(UpdateError, match="download from GitHub failed"):
        update.download(NEW, tmp_path / "a")


def test_check_release_runs_the_new_version_with_this_config(tmp_path):
    release = tmp_path / "releases" / NEW
    package = release / "comma_telemetry_agent"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "__main__.py").write_text(
        "import os, pathlib, sys\n"
        "home = pathlib.Path(os.environ['COMMA_TELEMETRY_HOME'])\n"
        "(home / 'seen').write_text(' '.join([*sys.argv[1:], str(pathlib.Path(__file__).parent.parent)]))\n"
        "sys.exit(int((home / 'exit').read_text()))\n"
    )
    (tmp_path / "exit").write_text("0")
    update.check_release(release, tmp_path)
    assert (tmp_path / "seen").read_text() == f"--check {release}"
    (tmp_path / "exit").write_text("4")
    with pytest.raises(UpdateError, match="exit code 4"):
        update.check_release(release, tmp_path)


def test_the_agent_sends_update_progress_at_once(tmp_path):
    agent, messaging, sender, clock = make()
    agent._updater = updater = make_updater(tmp_path)
    messaging.push("deviceState", device_state(started=True))
    agent.step()
    assert sender.latest[-1]["agent"] == {"version": __version__, "can_update": True}

    ask(updater)
    clock.mono += 0.5
    agent.step()
    assert sender.latest[-1]["agent"]["update"]["state"] == "waiting"
    clock.mono += 60.0                                       # deviceState is stale: not known to be parked
    agent.step()
    assert sender.latest[-1]["agent"]["update"]["state"] == "waiting"
    messaging.push("deviceState", device_state(started=False))
    clock.mono += 0.5
    agent.step()
    assert sender.latest[-1]["agent"]["update"]["state"] == "installing"
    updater._thread.join(timeout=10)
    clock.mono += 0.5
    agent.step()
    assert updater.restart is True


def test_versions_match():
    # Home Assistant asks for the release tagged with the integration's version.
    manifest = json.loads((ROOT / "custom_components" / "comma_telemetry" / "manifest.json").read_text())
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert manifest["version"] == project["project"]["version"] == __version__
    assert parse_version(__version__) is not None
    assert update.declared_version(ROOT / "agent") == __version__


# --- run.sh ------------------------------------------------------------------

# Stands in for python3. Each start appends the folder it was started from to
# "starts" and then does what the first line of "script" says.
FAKE_PYTHON = """#!/usr/bin/env bash
H="$COMMA_TELEMETRY_HOME"
echo "${PWD#"$H"}|${PYTHONPATH##*:}|$COMMA_TELEMETRY_RUNS_RELEASES" >> "$H/starts"
line="$(head -n 1 "$H/script")"
sed -i 1d "$H/script"
eval "$line"
"""


@pytest.fixture
def run_sh(tmp_path):
    if not shutil.which("bash") or os.path.exists("/usr/local/venv/bin/python3"):
        pytest.skip("needs bash, and a machine that is not a comma")
    home, tools = tmp_path / "home", tmp_path / "bin"
    (home / "comma_telemetry_agent").mkdir(parents=True)
    tools.mkdir()
    shutil.copy(ROOT / "agent" / "run.sh", home / "run.sh")
    stubs = {"python3": FAKE_PYTHON, "sleep": "#!/bin/sh\n", "flock": "#!/bin/sh\n",
             "nice": '#!/bin/sh\nshift 2\nexec "$@"\n', "ionice": '#!/bin/sh\nshift 2\nexec "$@"\n'}
    for name, text in stubs.items():
        (tools / name).write_text(text)
        (tools / name).chmod(stat.S_IRWXU)

    def run(*script):
        """Start run.sh. The last line of the script has to end the loop."""
        (home / "script").write_text("\n".join(script) + "\n")
        (home / "starts").write_text("")
        env = {**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}
        subprocess.run([str(home / "run.sh")], env=env, timeout=20, check=False)
        starts = [line.split("|") for line in (home / "starts").read_text().splitlines()]
        for folder, path, supported in starts:
            assert path == f"{home}{folder}" and supported == "1"
        return [folder for folder, _path, _supported in starts]

    run.home = home
    return run


def add_release(home, version, current=False):
    (home / "releases" / version / "comma_telemetry_agent").mkdir(parents=True)
    if current:
        (home / "current").symlink_to(f"releases/{version}")


STOP = 'touch "$H/disabled"'
SWITCH = 'printf %s "{before}" > "$H/trial"; ln -sfn releases/{version} "$H/current"'


def test_run_sh_starts_the_installed_version_and_then_the_release(run_sh):
    add_release(run_sh.home, "2.0.0")
    # The old version switches, the new one reaches Home Assistant, and both later exits are ordinary.
    starts = run_sh(SWITCH.format(before="", version="2.0.0"), 'rm "$H/trial"; exit 1', "exit 0", STOP)
    assert starts == ["", "/releases/2.0.0", "/releases/2.0.0", "/releases/2.0.0"]


def test_run_sh_goes_back_when_a_new_version_exits_early(run_sh):
    add_release(run_sh.home, "2.0.0")
    add_release(run_sh.home, "3.0.0")
    # Exit code 2 normally ends the loop. A new version that rejects the config must not end it.
    starts = run_sh(SWITCH.format(before="", version="2.0.0"), "exit 2", STOP)
    assert starts == ["", "/releases/2.0.0", ""]
    assert not (run_sh.home / "current").is_symlink() and not (run_sh.home / "trial").exists()

    (run_sh.home / "disabled").unlink()
    (run_sh.home / "current").symlink_to("releases/2.0.0")
    starts = run_sh(SWITCH.format(before="releases/2.0.0", version="3.0.0"), "exit 1", STOP)
    assert starts == ["/releases/2.0.0", "/releases/3.0.0", "/releases/2.0.0"]


def test_run_sh_goes_back_at_boot_when_a_trial_was_never_settled(run_sh):
    add_release(run_sh.home, "2.0.0", current=True)
    (run_sh.home / "trial").write_text("")
    assert run_sh(STOP) == [""]
    assert not (run_sh.home / "trial").exists()


def test_run_sh_still_stops_on_a_bad_config(run_sh):
    assert run_sh("exit 2") == [""]


def test_run_sh_ignores_a_broken_link(run_sh):
    (run_sh.home / "current").symlink_to("releases/gone")
    assert run_sh(STOP) == [""]


def test_the_sender_passes_replies_on(tmp_path):
    from comma_telemetry_agent.transport import Sender

    def empty():
        raise ValueError("no JSON")

    answers = [NS(status_code=200, json=lambda: {"ok": True}), NS(status_code=200, json=empty),
               NS(status_code=500, json=lambda: {"ok": True})]
    replies = []
    session = NS(post=lambda url, json=None, timeout=None: answers.pop(0))
    sender = Sender("https://ha.example/x", tmp_path / "outbox", session_factory=lambda: session,
                    on_reply=replies.append)
    results = []
    for _ in range(3):
        sender.submit_latest({})
        results.append(sender.flush_once())
    assert results == [True, True, False] and replies == [{"ok": True}]


def test_archive_url_points_to_this_repository():
    manifest = json.loads((ROOT / "custom_components" / "comma_telemetry" / "manifest.json").read_text())
    assert re.match(re.escape(manifest["documentation"]) + "/", update.ARCHIVE_URL)
