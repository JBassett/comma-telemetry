import json
from types import SimpleNamespace

from comma_telemetry_agent.transport import Sender


class FakeSession:
    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.posts = []

    def post(self, url, json=None, timeout=None):
        self.posts.append((url, json))
        status = self.statuses.pop(0) if self.statuses else 200
        if status == "error":
            raise ConnectionError("down")
        return SimpleNamespace(status_code=status)


def make(tmp_path, statuses=()):
    session = FakeSession(statuses)
    return Sender("https://ha.example/api/webhook/x", tmp_path / "outbox", session_factory=lambda: session), session


def test_only_the_newest_telemetry_is_sent(tmp_path):
    sender, session = make(tmp_path)
    sender.submit_latest({"n": 1})
    sender.submit_latest({"n": 2})
    assert sender.flush_once() is True
    assert [body for _url, body in session.posts] == [{"n": 2}]
    assert sender.last_success is not None


def test_durable_messages_survive_failures_and_are_retried(tmp_path):
    sender, session = make(tmp_path, statuses=["error", 500, 200])
    sender.enqueue_durable({"drive": 1})
    assert sender.flush_once() is False            # connection error
    assert sender.flush_once() is False            # HTTP 500
    assert len(list((tmp_path / "outbox").glob("*.json"))) == 1
    assert sender.failures == 2
    assert sender.flush_once() is True
    assert list((tmp_path / "outbox").glob("*.json")) == []
    assert session.posts[-1][1] == {"drive": 1}


def test_outbox_is_read_back_from_disk(tmp_path):
    first, _ = make(tmp_path, statuses=["error"])
    first.enqueue_durable({"drive": 7})
    assert first.flush_once() is False

    second, session = make(tmp_path)               # a restarted agent
    assert second.flush_once() is True
    assert session.posts == [("https://ha.example/api/webhook/x", {"drive": 7})]


def test_unreadable_outbox_files_are_dropped(tmp_path):
    sender, session = make(tmp_path)
    (tmp_path / "outbox" / "000000000000001.json").write_text("{not json")
    assert sender.flush_once() is True
    assert session.posts == []
    assert list((tmp_path / "outbox").glob("*.json")) == []


def test_thread_starts_and_stops(tmp_path):
    sender, session = make(tmp_path)
    sender.start()
    sender.submit_latest({"n": 1})
    for _ in range(200):
        if session.posts:
            break
        import time

        time.sleep(0.01)
    sender.stop()
    sender.join(timeout=2)
    assert not sender.is_alive()
    assert json.dumps(session.posts[0][1]) == '{"n": 1}'
