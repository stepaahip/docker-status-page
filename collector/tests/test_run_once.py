"""
Tests for one collection pass (run_once) with a fake Docker client.
They check parallel collection and the DB rules for failures and removals.
"""

import pytest
from docker.errors import NotFound

from app import db
from app.main import run_once
from tests.test_db import make_snapshot

OLD_TIME = "2000-01-01T00:00:00+00:00"


class FakeContainer:
    """Minimal stand-in for docker.models.containers.Container."""

    def __init__(self, cid, name, status="running", reload_error=None):
        self.id = cid
        self.name = name
        self.status = status
        self.short_id = cid[:12]
        self._reload_error = reload_error
        self.stats_called = False
        self.attrs = {
            "Id": cid,
            "Config": {"Image": "nginx:1.27", "Labels": {}},
            "State": {"Status": status, "StartedAt": "2026-11-23T10:00:00Z"},
            "Created": "2026-11-23T09:00:00Z",
            "NetworkSettings": {"Networks": {"bridge": {}}},
        }

    def reload(self):
        if self._reload_error:
            raise self._reload_error

    def stats(self, stream=False):
        self.stats_called = True
        return {
            "cpu_stats": {"cpu_usage": {"total_usage": 200}, "system_cpu_usage": 2000,
                          "online_cpus": 1},
            "precpu_stats": {"cpu_usage": {"total_usage": 100}, "system_cpu_usage": 1000},
            "memory_stats": {"usage": 100, "limit": 400},
        }


class FakeApi:
    """Low-level API part used for container sizes."""

    def __init__(self, size_rows):
        self._size_rows = size_rows

    def containers(self, all=False, size=False):
        return self._size_rows


class FakeClient:
    def __init__(self, containers=None, list_error=None, size_rows=None):
        self._containers = containers or []
        self._list_error = list_error
        self.containers = self  # so client.containers.list() works
        self.api = FakeApi(size_rows or [])

    def list(self, all=False):
        if self._list_error:
            raise self._list_error
        return self._containers


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "test.db")
    db.init_schema(connection)
    yield connection
    connection.close()


def ids(conn):
    return sorted(r["id"] for r in db.fetch_containers(conn))


def test_running_container_saved_with_metrics(conn):
    stats = run_once(FakeClient([FakeContainer("a1", "web")]), conn, max_workers=2)

    [row] = db.fetch_containers(conn)
    assert row["cpu_percent"] == 10.0
    assert row["mem_percent"] == 25.0
    assert (stats.found, stats.saved, stats.failed, stats.removed) == (1, 1, 0, 0)


def test_stopped_container_has_no_metrics_and_no_stats_call(conn):
    c = FakeContainer("s1", "worker", status="exited")
    run_once(FakeClient([c]), conn, max_workers=2)

    [row] = db.fetch_containers(conn)
    assert row["status"] == "exited"
    assert row["cpu_percent"] is None
    assert row["mem_usage_bytes"] is None
    assert c.stats_called is False


def test_many_containers_collected_in_parallel(conn):
    containers = [FakeContainer(f"id{i:02}", f"c{i:02}") for i in range(25)]
    stats = run_once(FakeClient(containers), conn, max_workers=4)

    assert stats.saved == 25
    assert len(db.fetch_containers(conn)) == 25


def test_docker_list_failure_raises_and_keeps_db(conn):
    db.upsert_snapshot(conn, make_snapshot(id="keep"), OLD_TIME)
    conn.commit()

    with pytest.raises(ConnectionError):
        run_once(FakeClient(list_error=ConnectionError("socket")), conn, max_workers=2)

    assert ids(conn) == ["keep"]


def test_removed_container_row_is_deleted(conn):
    db.upsert_snapshot(conn, make_snapshot(id="gone"), OLD_TIME)
    conn.commit()

    stats = run_once(FakeClient([FakeContainer("a1", "web")]), conn, max_workers=2)

    assert ids(conn) == ["a1"]
    assert stats.removed == 1


def test_container_disappearing_during_collection_is_dropped(conn):
    db.upsert_snapshot(conn, make_snapshot(id="race"), OLD_TIME)
    conn.commit()
    c = FakeContainer("race", "race", reload_error=NotFound("no such container"))

    stats = run_once(FakeClient([c]), conn, max_workers=2)

    assert ids(conn) == []
    assert (stats.saved, stats.failed) == (0, 0)


def test_unexpected_error_keeps_previous_row(conn):
    db.upsert_snapshot(conn, make_snapshot(id="flaky", status="running"), OLD_TIME)
    conn.commit()
    c = FakeContainer("flaky", "flaky", reload_error=RuntimeError("boom"))

    stats = run_once(FakeClient([c, FakeContainer("ok1", "ok")]), conn, max_workers=2)

    assert ids(conn) == ["flaky", "ok1"]
    assert stats.failed == 1
    flaky = next(r for r in db.fetch_containers(conn) if r["id"] == "flaky")
    assert flaky["status"] == "running"       # old data kept
    assert flaky["last_seen_at"] != OLD_TIME  # but marked as seen


def test_unavailable_stats_saved_as_null(conn):
    def broken_stats(stream=False):
        raise RuntimeError("stats timeout")

    c = FakeContainer("n1", "nostats")
    c.stats = broken_stats

    stats = run_once(FakeClient([c]), conn, max_workers=2)

    [row] = db.fetch_containers(conn)
    assert stats.saved == 1
    assert row["status"] == "running"
    assert row["cpu_percent"] is None  # None, never 0
    assert row["mem_usage_bytes"] is None


def test_sizes_saved_when_enabled(conn):
    client = FakeClient([FakeContainer("a1", "web")],
                        size_rows=[{"Id": "a1", "SizeRw": 42, "SizeRootFs": 4200}])

    run_once(client, conn, max_workers=2, collect_size=True)

    [row] = db.fetch_containers(conn)
    assert (row["size_rw_bytes"], row["size_root_fs_bytes"]) == (42, 4200)


def test_sizes_not_requested_when_disabled(conn):
    client = FakeClient([FakeContainer("a1", "web")],
                        size_rows=[{"Id": "a1", "SizeRw": 42, "SizeRootFs": 4200}])

    run_once(client, conn, max_workers=2, collect_size=False)

    [row] = db.fetch_containers(conn)
    assert row["size_rw_bytes"] is None


def test_state_fields_saved(conn):
    c = FakeContainer("x1", "crashy", status="exited")
    c.attrs["State"].update({"ExitCode": 137, "OOMKilled": True,
                             "FinishedAt": "2026-11-23T11:00:00Z",
                             "Health": {"Status": "unhealthy"}})
    c.attrs["RestartCount"] = 4
    c.attrs["NetworkSettings"]["Ports"] = {"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8080"}]}

    run_once(FakeClient([c]), conn, max_workers=1)

    [row] = db.fetch_containers(conn)
    assert row["exit_code"] == 137
    assert row["oom_killed"] is True
    assert row["health"] == "unhealthy"
    assert row["restart_count"] == 4
    assert row["finished_at"] == "2026-11-23T11:00:00Z"
    assert row["ports"] == [{"container_port": 80, "protocol": "tcp",
                             "host_ip": "0.0.0.0", "host_port": 8080}]
