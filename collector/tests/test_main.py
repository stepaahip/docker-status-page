"""The collector process: single pass (--once), the service loop, shutdown by signal."""

import logging
import os
import signal
import threading
import time
from contextlib import closing

import pytest

from app import db, events
from app import main as collector_main
from tests.test_run_once import FakeClient, FakeContainer


class Client(FakeClient):
    """FakeClient plus the calls that only main() makes."""

    closed = False

    def version(self):
        return {"Version": "29.0", "ApiVersion": "1.52"}

    def df(self):
        return {"LayersSize": 5000, "Volumes": []}

    def close(self):
        self.closed = True


@pytest.fixture
def run(tmp_path, monkeypatch):
    """run(clients, *args): main() with these Docker clients, one per connection (exception = no Docker)."""
    monkeypatch.setenv("COLLECTOR_DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("COLLECTOR_TRIGGER_DIR", str(tmp_path / "trigger"))
    monkeypatch.setenv("COLLECTOR_HEARTBEAT_FILE", str(tmp_path / "heartbeat"))
    monkeypatch.setenv("COLLECTOR_INTERVAL_SECONDS", "1")
    # The events thread has its own tests and its own Docker client
    monkeypatch.setattr(events.EventsWatcher, "run", lambda self, stop: stop.wait())
    handlers = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    level = logging.getLogger().level

    def start(clients, *args):
        waiting = list(clients)

        def get_client(max_workers):
            client = waiting.pop(0)
            if isinstance(client, Exception):
                raise client
            return client

        monkeypatch.setattr(collector_main, "get_client", get_client)
        monkeypatch.setattr("sys.argv", ["app.main", *args])
        return collector_main.main()

    yield start
    for number, handler in handlers.items():
        signal.signal(number, handler)
    logging.getLogger().setLevel(level)


def stored(tmp_path):
    with closing(db.connect(tmp_path / "test.db")) as conn:
        names = [row["name"] for row in db.fetch_containers(conn)]
        usage = [row["value"] for row in conn.execute("SELECT value FROM host_usage")]
    return names, usage


def terminate_when(condition):
    """Send SIGTERM to this process, like `docker stop`, once the condition is true (or after 10 s)."""

    def wait():
        deadline = time.monotonic() + 10
        while not condition() and time.monotonic() < deadline:
            time.sleep(0.02)
        os.kill(os.getpid(), signal.SIGTERM)

    thread = threading.Thread(target=wait)
    thread.start()
    return thread


def test_once_saves_data_and_disk_usage(run, tmp_path):
    assert run([Client([FakeContainer("a1", "web")])], "--once") == 0
    assert stored(tmp_path) == (["web"], [5000])


def test_once_without_sizes(run, tmp_path, monkeypatch):
    monkeypatch.setenv("COLLECTOR_COLLECT_SIZE", "false")
    assert run([Client([FakeContainer("a1", "web")])], "--once") == 0
    assert stored(tmp_path) == (["web"], [])


def test_once_fails_without_docker(run, tmp_path, caplog):
    assert run([ConnectionError("no docker")], "--once") == 1
    assert stored(tmp_path) == ([], [])
    assert "Collection pass failed" in caplog.text


def test_service_runs_until_sigterm(run, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    heartbeat = tmp_path / "heartbeat"
    request = tmp_path / "trigger" / "refresh.request"
    request.parent.mkdir()
    request.touch()

    killer = terminate_when(lambda: heartbeat.exists() and not request.exists())
    assert run([Client([FakeContainer("a1", "web")])]) == 0
    killer.join()

    assert stored(tmp_path) == (["web"], [5000])
    assert heartbeat.read_text() == "1"  # the interval, for the health check
    assert not request.exists()  # the manual refresh is done
    assert "Received SIGTERM" in caplog.text
    assert caplog.messages[-1] == "Collector stopped"
    assert "logs" not in [t.name for t in threading.enumerate()]


def test_service_reconnects_after_a_failed_pass(run, tmp_path):
    broken = Client(list_error=ConnectionError("proxy down"))
    heartbeat = tmp_path / "heartbeat"
    request = tmp_path / "trigger" / "refresh.request"
    request.parent.mkdir()
    request.touch()
    state = {}

    class Second(Client):
        def version(self):  # the reconnect: what did the failed pass leave behind?
            state.update(closed=broken.closed, request=request.exists(), heartbeat=heartbeat.exists())
            return super().version()

    killer = terminate_when(heartbeat.exists)
    assert run([broken, Second([FakeContainer("a1", "web")])]) == 0
    killer.join()

    # The request is cleared (the button must not hang), but there is no sign of health
    assert state == {"closed": True, "request": False, "heartbeat": False}
    assert stored(tmp_path)[0] == ["web"]


def test_secrets_warning(run, tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("COLLECTOR_INSPECT_SHOW_SECRETS", "true")
    killer = terminate_when((tmp_path / "heartbeat").exists)
    run([Client()])
    killer.join()
    assert "COLLECTOR_INSPECT_SHOW_SECRETS is on" in caplog.text
