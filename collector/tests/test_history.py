"""Metrics history: the points stored for the charts on the container page."""

import pytest
from docker.errors import NotFound

from app import db
from app.main import run_once
from tests.test_db import make_snapshot
from tests.test_run_once import FakeClient, FakeContainer


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "test.db")
    db.init_schema(connection)
    yield connection
    connection.close()


def points(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM metrics_history ORDER BY container_id, time_ms")]


def add(conn, time_ms, **overrides):
    """A container with one point at the given time."""
    snapshot = make_snapshot(**overrides)
    db.upsert_snapshot(conn, snapshot, "2026-12-01T12:00:00+00:00")
    db.insert_history_point(conn, snapshot, time_ms)


def test_pass_adds_a_point_per_container(conn):
    containers = [FakeContainer("a1", "web"), FakeContainer("b2", "job", status="exited")]
    run_once(FakeClient(containers), conn, max_workers=1)

    web, job = points(conn)
    assert (web["container_id"], web["running"]) == ("a1", 1)
    assert (web["cpu_percent"], web["mem_usage_bytes"], web["pids"]) == (10.0, 100, 3)
    assert (web["net_rx_bytes"], web["net_tx_bytes"]) == (1000, 500)
    assert (web["block_read_bytes"], web["block_write_bytes"]) == (4096, 0)
    assert web["started_at"] == "2026-11-23T10:00:00Z"
    # Stopped is known, not "unknown": the dashboard shows it as 0
    assert (job["container_id"], job["running"], job["cpu_percent"]) == ("b2", 0, None)
    assert web["time_ms"] == job["time_ms"]


@pytest.mark.parametrize(
    ("status", "running"),
    [("running", 1), ("paused", 1), ("exited", 0), ("created", 0), ("restarting", 0), ("dead", 0)],
)
def test_running_flag(conn, status, running):
    add(conn, 1000, status=status)
    assert points(conn)[0]["running"] == running


def test_failed_container_has_no_point(conn):
    broken = FakeContainer("a1", "web", reload_error=RuntimeError("timeout"))
    run_once(FakeClient([broken]), conn, max_workers=1)
    assert points(conn) == []


def test_history_of_a_removed_container_is_deleted(conn):
    web, job = FakeContainer("a1", "web"), FakeContainer("b2", "job")
    run_once(FakeClient([web, job]), conn, max_workers=1)
    job = FakeContainer("b2", "job", reload_error=NotFound("gone"))
    run_once(FakeClient([web, job]), conn, max_workers=1)
    assert {p["container_id"] for p in points(conn)} == {"a1"}


def test_old_points_are_deleted_in_a_pass(conn):
    add(conn, 1000, id="a1")  # 1970
    run_once(FakeClient([FakeContainer("a1", "web")]), conn, max_workers=1, history_minutes=60)
    [point] = points(conn)
    assert point["time_ms"] > 1000


def test_prune_by_age_keeps_the_limit_itself(conn):
    for time_ms in (1000, 2000, 3000):
        add(conn, time_ms)
    db.prune_history(conn, older_than_ms=2000)
    assert [p["time_ms"] for p in points(conn)] == [2000, 3000]


def test_prune_by_rows_drops_whole_passes(conn):
    for time_ms in (1000, 2000, 3000):
        for container_id in ("a1", "b2"):
            add(conn, time_ms, id=container_id)
    db.prune_history(conn, older_than_ms=0, max_rows=6)
    assert len(points(conn)) == 6
    db.prune_history(conn, older_than_ms=0, max_rows=5)
    assert [p["time_ms"] for p in points(conn)] == [2000, 3000, 2000, 3000]


def test_zero_minutes_turns_the_history_off(conn):
    client = FakeClient([FakeContainer("a1", "web")])
    run_once(client, conn, max_workers=1)
    assert len(points(conn)) == 1
    run_once(client, conn, max_workers=1, history_minutes=0)
    assert points(conn) == []
