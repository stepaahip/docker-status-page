"""Docker events: parsing, storage, resuming the stream, cleanup."""

import threading

import pytest

from app import db, events
from app.events import EventsWatcher, parse_event, since_argument

CID = "a" * 64
T0 = 1_797_000_000_123_456_789  # timeNano


def raw_event(action, time_nano=T0, container_id=CID, **attributes):
    attrs = {"name": "web", "image": "nginx:1.27", "com.docker.compose.project": "shop", **attributes}
    return {
        "Type": "container",
        "Action": action,
        "Actor": {"ID": container_id, "Attributes": attrs},
        "time": time_nano // 1_000_000_000,
        "timeNano": time_nano,
    }


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "test.db")
    db.init_schema(connection)
    yield connection
    connection.close()


# --- Parsing ---------------------------------------------------------------------


def test_parse_die_event():
    event = parse_event(raw_event("die", exitCode="137", **{"SECRET": "label value"}))
    assert event.action == "die"
    assert event.exit_code == 137
    assert event.container_id == CID
    assert event.container_name == "web"
    assert event.image == "nginx:1.27"
    assert event.compose_project == "shop"
    assert event.time == "2026-12-11T14:40:00.123456+00:00"
    # Labels are not stored
    assert "label value" not in str(event.to_dict())


def test_parse_kill_and_health_events():
    assert parse_event(raw_event("kill", signal="15")).signal == "15"
    health = parse_event(raw_event("health_status: unhealthy"))
    assert health.action == "health_status"
    assert health.health == "unhealthy"
    assert health.exit_code is None and health.signal is None


@pytest.mark.parametrize(
    "raw",
    [
        raw_event("exec_start: sh"),  # not a watched action
        raw_event("attach"),
        {**raw_event("start"), "Type": "network"},
        raw_event("start", container_id="../etc"),
        {"Type": "container", "Action": "start"},  # no actor
        {**raw_event("start"), "timeNano": None, "time": None},
        "not a dict",
    ],
)
def test_parse_ignores_other_events(raw):
    assert parse_event(raw) is None


def test_parse_uses_seconds_without_time_nano():
    raw = {**raw_event("start"), "timeNano": None}
    assert parse_event(raw).time_nano == (T0 // 1_000_000_000) * 1_000_000_000


def test_since_argument():
    assert since_argument(T0) == "1797000000.123456789"
    assert since_argument(5) == "0.000000005"


# --- Storage and cleanup -----------------------------------------------------------


def test_duplicate_event_is_ignored(conn):
    event = parse_event(raw_event("start"))
    assert db.insert_event(conn, event) is True
    assert db.insert_event(conn, event) is False
    assert len(db.fetch_events(conn)) == 1
    assert db.last_event_time_nano(conn) == T0


def test_prune_by_age_and_count(conn, monkeypatch):
    day = 86400 * 1_000_000_000
    for n in range(5):
        db.insert_event(conn, parse_event(raw_event("start", time_nano=T0 - n * day)))
    watcher = EventsWatcher(conn, retention_days=lambda: 2)
    now = T0 / 1_000_000_000

    # Older than 2 days: the events of 3 and 4 days ago
    assert watcher.prune(conn, now=now) == 2
    monkeypatch.setattr(events, "MAX_EVENTS", 2)
    assert watcher.prune(conn, now=now) == 1
    assert [e["time_nano"] for e in db.fetch_events(conn)] == [T0, T0 - day]  # newest kept


# --- Streaming -----------------------------------------------------------------------


class FakeStream:
    def __init__(self, items, error=None):
        self.items = items
        self.error = error
        self.closed = False

    def __iter__(self):
        yield from self.items
        if self.error:
            raise self.error

    def close(self):
        self.closed = True


class FakeClient:
    def __init__(self, stream):
        self.stream = stream
        self.calls = []
        self.closed = False

    def events(self, **kwargs):
        self.calls.append(kwargs)
        return self.stream

    def close(self):
        self.closed = True


def test_watch_stores_events_and_resumes_from_the_last_one(conn, monkeypatch):
    # "Now" is a minute after the test events: with the real clock they would become older than
    # the 7-day retention and the first clean-up during the stream would remove them
    monkeypatch.setattr(events.time, "time", lambda: T0 / 1_000_000_000 + 60)
    first = FakeClient(FakeStream([raw_event("create"), raw_event("start", time_nano=T0 + 5)]))
    watcher = EventsWatcher(conn, lambda: 7, client_factory=lambda: first)

    assert watcher.watch_once(conn, threading.Event()) == 2
    assert first.calls[0]["filters"] == {"type": ["container"], "event": list(events.WATCHED_ACTIONS)}
    assert first.calls[0]["decode"] is True
    assert first.closed

    # The stream ended (proxy idle timeout); the next one starts at the last stored event,
    # which Docker sends again
    second = FakeClient(
        FakeStream([raw_event("start", time_nano=T0 + 5), raw_event("die", time_nano=T0 + 9, exitCode="1")])
    )
    watcher.client_factory = lambda: second
    assert watcher.watch_once(conn, threading.Event()) == 1
    assert second.calls[0]["since"] == since_argument(T0 + 5)
    assert [e["action"] for e in db.fetch_events(conn)] == ["die", "start", "create"]


def test_first_start_reads_the_retention_period(conn, monkeypatch):
    client = FakeClient(FakeStream([]))
    monkeypatch.setattr(events.time, "time", lambda: 1_797_000_000.0)
    watcher = EventsWatcher(conn, lambda: 7, client_factory=lambda: client)
    watcher.watch_once(conn, threading.Event())
    assert client.calls[0]["since"] == since_argument((1_797_000_000 - 7 * 86400) * 1_000_000_000)


def test_stream_error_after_opening_is_not_raised(conn):
    client = FakeClient(FakeStream([raw_event("start")], error=ConnectionError("closed by the proxy")))
    watcher = EventsWatcher(conn, lambda: 7, client_factory=lambda: client)
    assert watcher.watch_once(conn, threading.Event()) == 1
    assert client.closed


def test_connection_failure_is_raised_and_run_retries(tmp_path, caplog):
    path = tmp_path / "events.db"
    setup = db.connect(path)
    db.init_schema(setup)
    setup.close()
    stop = threading.Event()
    attempts = []

    def failing_client():
        attempts.append(1)
        if len(attempts) >= 2:
            stop.set()
        raise ConnectionError("proxy down")

    watcher = EventsWatcher(path, lambda: 7, client_factory=failing_client)
    with pytest.raises(ConnectionError):
        conn = db.connect(path)
        try:
            watcher.watch_once(conn, stop)
        finally:
            conn.close()

    attempts.clear()
    stop.clear()
    watcher.run(stop)  # returns once stop is set by the second attempt
    assert len(attempts) == 2
    assert "Cannot read Docker events" in caplog.text


def test_close_ends_the_open_stream(conn):
    stream = FakeStream([])
    watcher = EventsWatcher(conn, lambda: 7)
    watcher._stream = stream
    watcher.close()
    assert stream.closed
    EventsWatcher(conn, lambda: 7).close()  # nothing open: no error
