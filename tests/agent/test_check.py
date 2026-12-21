from types import SimpleNamespace

import pytest
from comma_telemetry_agent import payload
from comma_telemetry_agent.agent import Agent
from comma_telemetry_agent.check import CheckResult, PostResult, Recorder, format_result, post_once, run_check
from comma_telemetry_agent.config import Config

from .helpers import PROFILES, FakeMessaging

URL = "https://ha.example/api/webhook/secret-id-123"
MESSAGE = payload.telemetry(1.0, {"type": "tici"}, {"fingerprint": "FORD_F_150_LIGHTNING_MK1"}, {"vehicle.speed": 0.0})


class FakeResponse:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body

    def json(self):
        if self._body is None:
            raise ValueError("no JSON")
        return self._body


def session(response=None, error=None):
    def post(url, json, timeout):
        if error is not None:
            raise error
        return response

    return lambda: SimpleNamespace(post=post)


def test_accepted_only_when_the_integration_says_ok():
    assert post_once(URL, MESSAGE, session(FakeResponse(200, {"ok": True}))).accepted


def test_an_empty_200_means_nobody_owns_that_webhook():
    # Home Assistant answers 200 with no body for a webhook ID it does not know.
    result = post_once(URL, MESSAGE, session(FakeResponse(200, None)))
    assert not result.accepted and "webhook ID" in result.detail


@pytest.mark.parametrize("status", [400, 404, 413, 502])
def test_http_errors_are_reported(status):
    result = post_once(URL, MESSAGE, session(FakeResponse(status, {"error": "x"})))
    assert not result.accepted and str(status) in result.detail


@pytest.mark.parametrize(
    "text",
    [
        f"HTTPSConnectionPool: Max retries exceeded with url: {URL}",
        # What requests really says: the host, then the path on its own.
        "HTTPSConnectionPool(host='ha.example', port=443): Max retries exceeded with url: /api/webhook/secret-id-123",
        "bad id secret-id-123 somewhere",
    ],
)
def test_network_errors_never_leak_the_webhook(text):
    result = post_once(URL, MESSAGE, session(error=ConnectionError(text)))
    assert not result.accepted
    assert "ConnectionError" in result.detail
    assert "secret-id-123" not in result.detail
    assert "Max retries" in result.detail or "bad id" in result.detail


class Clock:
    """Advances half a second each time the agent loop asks whether to stop."""

    def __init__(self):
        self.now = 100.0

    def __call__(self):
        self.now += 0.25
        return self.now


def make_agent(recorder, tmp_path, profile=None):
    messaging = FakeMessaging()
    agent = Agent(
        config=Config(webhook_url=URL, profile=profile),
        profiles_dir=PROFILES,
        messaging=messaging,
        available_services={"deviceState", "carState", "can"},
        sender=recorder,
        state_path=tmp_path / "state.json",
    )
    return agent, messaging


def test_run_check_reports_fields_and_posts_once(tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    recorder = Recorder()
    agent, _messaging = make_agent(recorder, tmp_path, profile="FORD_F_150_LIGHTNING_MK1")
    posted = []

    def factory():
        def post(url, json, timeout):
            posted.append((url, json))
            return FakeResponse(200, {"ok": True})

        return SimpleNamespace(post=post)

    result = run_check(agent, recorder, seconds=3.0, url=URL, session_factory=factory, monotonic=Clock())
    assert result.ok
    assert result.profile_name == "Ford F-150 Lightning"
    assert len(posted) == 1 and posted[0][0] == URL and posted[0][1]["type"] == "telemetry"
    assert recorder.durable == []
    # The fake bus is silent, as with the truck asleep.
    assert any("asleep" in note for note in result.notes)

    text = format_result(result)
    assert "Check passed." in text and "Home Assistant accepted" in text
    assert "secret-id-123" not in text


def test_run_check_without_a_url_posts_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    recorder = Recorder()
    agent, _messaging = make_agent(recorder, tmp_path)

    def factory():
        raise AssertionError("must not post")

    result = run_check(agent, recorder, seconds=2.0, url=None, session_factory=factory, monotonic=Clock())
    assert result.ok and result.post is None
    assert any("nothing was posted" in note for note in result.notes)
    assert any("not identified a car" in note for note in result.notes)


def test_a_refused_post_fails_the_check(tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    recorder = Recorder()
    agent, _messaging = make_agent(recorder, tmp_path)
    result = run_check(
        agent, recorder, seconds=2.0, url=URL, session_factory=session(FakeResponse(200, None)), monotonic=Clock()
    )
    assert not result.ok
    assert "Check FAILED." in format_result(result)


def test_position_is_not_printed():
    fields = {"location.latitude": 12.345678, "location.longitude": -98.765432, "vehicle.speed": 3.0}
    message = payload.telemetry(1.0, {"type": "tici"}, {}, fields)
    text = format_result(CheckResult(message, 1, 2.5, None, PostResult(True, "ok")))
    assert "12.345" not in text and "98.765" not in text
    assert "location.latitude" in text and "not shown" in text
