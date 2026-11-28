"""Tests for the Volumes pages and the volume helpers."""

import json
import sqlite3
from contextlib import closing

from app import inventory
from tests.test_routes import add_row, iso

# Same columns as the collector's `volumes` table
VOLUMES_SCHEMA = """
CREATE TABLE IF NOT EXISTS volumes (
    name TEXT PRIMARY KEY, driver TEXT, scope TEXT, created_at TEXT, labels TEXT NOT NULL,
    options TEXT NOT NULL, anonymous INTEGER NOT NULL, compose_project TEXT, last_seen_at TEXT NOT NULL,
    size_bytes INTEGER, size_measured_at TEXT
)
"""
ANON = "f" * 64


def add_volume(db_path, name, anonymous=False, options=None, labels=None, project=None, age=3600, size=None):
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute(VOLUMES_SCHEMA)
        conn.execute(
            "INSERT INTO volumes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                name,
                "local",
                "local",
                iso(age),
                json.dumps(labels or {}),
                json.dumps(options or {}),
                int(anonymous),
                project,
                iso(5),
                size,
                iso(60) if size is not None else None,
            ),
        )


def setup_volumes(db_path):
    add_row(db_path)  # container "web" mounts volume "shop_static"
    add_volume(
        db_path, "shop_static", project="shop", labels={"com.docker.compose.project": "shop"}, size=2048
    )
    add_volume(
        db_path, "backup_data", options={"type": "cifs", "o": "username=bob,password=***"}, age=60, size=1024
    )
    add_volume(db_path, ANON, anonymous=True, age=7200)  # size not measured yet


# --- helpers ---------------------------------------------------------------


def vol(name, anonymous=False, created=None):
    return {
        "name": name,
        "anonymous": anonymous,
        "labels": {},
        "options": {},
        "driver": "local",
        "compose_project": None,
        "created_at": created,
    }


def test_attach_volume_usage():
    containers = [
        {
            "id": "2",
            "name": "b",
            "mounts": [{"type": "volume", "name": "data", "destination": "/d", "read_only": True}],
        },
        {
            "id": "1",
            "name": "a",
            "mounts": [
                {"type": "volume", "name": "data", "destination": "/x"},
                {"type": "bind", "source": "/srv", "destination": "/srv"},
            ],
        },
    ]
    data, anon = inventory.attach_volume_usage([vol("data"), vol(ANON, anonymous=True)], containers)
    assert [u["container"]["name"] for u in data["mounts"]] == ["a", "b"]
    assert data["mounts"][1]["read_only"] is True
    assert data["remove_command"] is None
    assert anon["display_name"] == "f" * 12
    assert anon["remove_command"] == "docker volume rm " + ANON
    assert inventory.volume_counts([data, anon]) == {"all": 2, "used": 1, "unused": 1, "anonymous": 1}


def test_remove_command_quotes_unusual_names():
    (v,) = inventory.attach_volume_usage([vol("my data")], [])
    assert v["remove_command"] == "docker volume rm 'my data'"


def test_sort_volumes_by_created_uses_real_time():
    volumes = inventory.attach_volume_usage(
        [
            vol("a", created="2026-11-23T10:00:00-04:00"),  # 14:00 UTC
            vol("b", created="2026-11-23T12:00:00Z"),  # 12:00 UTC
            vol("c"),
        ],
        [],
    )
    assert [v["name"] for v in inventory.sort_volumes(volumes, "created", True)] == ["a", "b", "c"]


# --- pages -----------------------------------------------------------------


def test_volumes_page(db_path, client):
    setup_volumes(db_path)
    html = client.get("/volumes").text
    assert "3 volumes · 3.0 KiB" in html and "unused: 2 (1.0 KiB)" in html
    assert "sizes measured 1m 0s ago" in html or "sizes measured 1m ago" in html
    assert 'href="/volumes/shop_static"' in html
    assert "web:/usr/share/nginx/html" in html  # who mounts it, and where
    assert 'data-copy="docker volume rm backup_data"' in html
    assert "<code>docker volume rm backup_data</code>" not in html  # per-row: only the button
    assert "docker volume rm shop_static" not in html  # in use: no command
    assert "anonymous" in html and 'aria-current="page">Volumes' in html
    assert "prune" not in html


def test_volumes_filters_bulk_commands_and_search(db_path, client):
    setup_volumes(db_path)
    unused = client.get("/volumes", params={"state": "unused"}).text
    assert 'data-copy="docker volume prune -a"' in unused and "shop_static" not in unused

    anonymous = client.get("/volumes", params={"state": "anonymous"}).text
    assert 'data-copy="docker volume prune"' in anonymous and "backup_data" not in anonymous

    by_container = client.get("/volumes", params={"q": "web"}).text
    assert "shop_static" in by_container and "backup_data" not in by_container


def test_volume_detail(db_path, client):
    setup_volumes(db_path)
    html = client.get("/volumes/shop_static").text
    assert 'href="/containers/abc"' in html and "/usr/share/nginx/html" in html
    assert "com.docker.compose.project" in html

    backup = client.get("/volumes/backup_data").text
    assert "password=***" in backup  # masked by the collector
    assert client.get("/volumes/nope").status_code == 404


def test_container_detail_links_mounted_volume(db_path, client):
    setup_volumes(db_path)
    assert 'href="/volumes/shop_static"' in client.get("/containers/abc").text


def test_volumes_page_before_collector_upgrade(db_path, client):
    add_row(db_path)
    assert "No volume data yet" in client.get("/volumes").text


def test_volumes_sort_by_size_unknown_last(db_path, client):
    setup_volumes(db_path)
    html = client.get("/volumes", params={"sort": "size"}).text
    assert html.index("shop_static") < html.index("backup_data") < html.index("f" * 12)


def test_volume_detail_shows_size(db_path, client):
    setup_volumes(db_path)
    assert "2.0 KiB" in client.get("/volumes/shop_static").text
