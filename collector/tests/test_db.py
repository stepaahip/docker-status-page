"""Tests for app.db using a temporary SQLite file (no Docker needed)."""

from dataclasses import replace

import pytest

from app import db
from app.models import ContainerSnapshot

T1 = "2026-11-23T10:00:00.000000+00:00"
T2 = "2026-11-23T10:01:00.000000+00:00"


def make_snapshot(**overrides) -> ContainerSnapshot:
    base = ContainerSnapshot(
        id="abc123",
        name="web",
        image="nginx:1.27",
        status="running",
        created_at="2026-11-01T00:00:00Z",
        started_at="2026-11-01T00:00:01Z",
        labels={"com.docker.compose.project": "shop"},
        networks=["shop_default"],
        cpu_percent=1.5,
        mem_usage_bytes=1024,
        mem_limit_bytes=4096,
        mem_percent=25.0,
        is_compose=True,
        compose_project="shop",
        compose_service="web",
    )
    return replace(base, **overrides)


@pytest.fixture
def conn(tmp_path):
    # Nested path checks that connect() creates missing directories
    connection = db.connect(tmp_path / "data" / "test.db")
    db.init_schema(connection)
    yield connection
    connection.close()


def test_init_schema_is_idempotent(conn):
    db.init_schema(conn)  # second call must not fail
    assert db.fetch_containers(conn) == []


def test_upsert_inserts_and_decodes_json(conn):
    db.upsert_snapshot(conn, make_snapshot(), T1)

    [row] = db.fetch_containers(conn)
    assert row["id"] == "abc123"
    assert row["labels"] == {"com.docker.compose.project": "shop"}
    assert row["networks"] == ["shop_default"]
    assert row["is_compose"] is True
    assert row["last_seen_at"] == T1


def test_upsert_twice_updates_instead_of_duplicating(conn):
    db.upsert_snapshot(conn, make_snapshot(), T1)
    db.upsert_snapshot(conn, make_snapshot(status="exited", cpu_percent=None), T2)

    rows = db.fetch_containers(conn)
    assert len(rows) == 1
    assert rows[0]["status"] == "exited"
    assert rows[0]["last_seen_at"] == T2


def test_missing_metrics_stored_as_null_not_zero(conn):
    db.upsert_snapshot(
        conn,
        make_snapshot(cpu_percent=None, mem_usage_bytes=None, mem_limit_bytes=None, mem_percent=None),
        T1,
    )
    [row] = db.fetch_containers(conn)
    assert row["cpu_percent"] is None
    assert row["mem_usage_bytes"] is None
    assert row["mem_percent"] is None


def test_delete_missing_removes_only_stale_rows(conn):
    db.upsert_snapshot(conn, make_snapshot(id="old", name="old"), T1)
    db.upsert_snapshot(conn, make_snapshot(id="new", name="new"), T2)

    removed = db.delete_missing(conn, run_started_at=T2)

    assert removed == 1
    assert [r["id"] for r in db.fetch_containers(conn)] == ["new"]


def test_mark_seen_protects_row_from_deletion(conn):
    db.upsert_snapshot(conn, make_snapshot(), T1)

    db.mark_seen(conn, "abc123", T2)
    removed = db.delete_missing(conn, run_started_at=T2)

    assert removed == 0
    [row] = db.fetch_containers(conn)
    assert row["last_seen_at"] == T2
    assert row["status"] == "running"  # old data kept


def test_mounts_and_sizes_roundtrip(conn):
    mounts = [{"type": "volume", "name": "data", "source": None, "destination": "/data", "read_only": False}]
    db.upsert_snapshot(conn, make_snapshot(mounts=mounts, size_rw_bytes=5, size_root_fs_bytes=50), T1)
    [row] = db.fetch_containers(conn)
    assert row["mounts"] == mounts
    assert (row["size_rw_bytes"], row["size_root_fs_bytes"]) == (5, 50)


def test_old_database_gets_new_columns(tmp_path):
    """A DB created by the previous version (no mounts/size columns) is upgraded."""
    path = tmp_path / "old.db"
    old = db.connect(path)
    old.execute("""
        CREATE TABLE containers (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, image TEXT, status TEXT,
            created_at TEXT, started_at TEXT, labels TEXT NOT NULL, networks TEXT NOT NULL,
            is_compose INTEGER NOT NULL, compose_project TEXT, compose_service TEXT,
            cpu_percent REAL, mem_usage_bytes INTEGER, mem_limit_bytes INTEGER,
            mem_percent REAL, last_seen_at TEXT NOT NULL)
    """)
    old.execute(
        """INSERT INTO containers VALUES
        ('old1', 'legacy', NULL, 'running', NULL, NULL, '{}', '[]', 0, NULL, NULL,
         NULL, NULL, NULL, NULL, ?)""",
        (T1,),
    )
    old.commit()

    db.init_schema(old)

    [row] = db.fetch_containers(old)
    assert row["name"] == "legacy"  # existing data kept
    assert row["mounts"] == []  # default for the new column
    assert row["size_rw_bytes"] is None
    assert row["health_log"] == []
    assert row["health_failing_streak"] == 0
    assert row["net_rx_bytes"] is None and row["pids"] is None
    old.close()


def test_init_schema_adds_image_id_to_old_database(tmp_path):
    old = db.connect(tmp_path / "old.db")
    old.execute(
        "CREATE TABLE containers (id TEXT PRIMARY KEY, name TEXT NOT NULL, image TEXT, status TEXT, "
        "created_at TEXT, started_at TEXT, labels TEXT NOT NULL, networks TEXT NOT NULL, "
        "is_compose INTEGER NOT NULL, compose_project TEXT, compose_service TEXT, cpu_percent REAL, "
        "mem_usage_bytes INTEGER, mem_limit_bytes INTEGER, mem_percent REAL, last_seen_at TEXT NOT NULL)"
    )
    db.init_schema(old)
    columns = {r["name"] for r in old.execute("PRAGMA table_info(containers)")}
    tables = {r["name"] for r in old.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "image_id" in columns
    assert {"images", "volumes"} <= tables
    old.close()


def test_delete_missing_rejects_unknown_table(conn):
    with pytest.raises(KeyError):
        db.delete_missing(conn, "2026", "users; DROP TABLE containers")


def test_old_image_rows_are_inspected_again(conn):
    """Rows saved before `command` existed (NULL) are not treated as known."""
    from app.models import ImageSnapshot

    old = ImageSnapshot("sha256:old", ["a:1"], [], None, 1, {}, "amd64", "linux")
    new = ImageSnapshot("sha256:new", ["b:1"], [], None, 1, {}, "amd64", "linux", "run", "")
    db.upsert_image(conn, old, "2026")
    db.upsert_image(conn, new, "2026")
    assert db.fetch_image_details(conn) == {"sha256:new": ("amd64", "linux", "run", "")}


def test_init_schema_adds_command_to_old_images_table(tmp_path):
    old = db.connect(tmp_path / "old.db")
    old.execute(
        "CREATE TABLE images (id TEXT PRIMARY KEY, tags TEXT NOT NULL, digests TEXT NOT NULL, "
        "created_at TEXT, size_bytes INTEGER, labels TEXT NOT NULL, architecture TEXT, os TEXT, "
        "last_seen_at TEXT NOT NULL)"
    )
    db.init_schema(old)
    columns = {r["name"] for r in old.execute("PRAGMA table_info(images)")}
    assert {"command", "working_dir"} <= columns
    old.close()


def test_volume_size_survives_regular_upserts(conn):
    from app.models import DiskUsage, VolumeSnapshot

    volume = VolumeSnapshot("data", "local", "local", None, {}, {}, False, None)
    db.upsert_volume(conn, volume, "2026-11-24T10:00:00")
    db.save_disk_usage(conn, DiskUsage({"data": 2048, "gone": 1}, 5000), "2026-11-24T10:00:01")

    db.upsert_volume(conn, volume, "2026-11-24T10:00:30")  # next pass, no new measurement
    (row,) = db.fetch_volumes(conn)
    assert (row["size_bytes"], row["size_measured_at"]) == (2048, "2026-11-24T10:00:01")
    usage = conn.execute("SELECT value FROM host_usage WHERE key = 'image_layers_bytes'").fetchone()
    assert usage["value"] == 5000
