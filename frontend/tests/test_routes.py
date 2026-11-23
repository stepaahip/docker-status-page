"""Dashboard tests with a temporary SQLite file shaped like the collector's DB."""

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.db import _connect_read_only
from app.main import app

# Same columns as the collector's `containers` table
SCHEMA = """
CREATE TABLE containers (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, image TEXT, status TEXT,
    created_at TEXT, started_at TEXT, labels TEXT NOT NULL, networks TEXT NOT NULL,
    is_compose INTEGER NOT NULL, compose_project TEXT, compose_service TEXT,
    cpu_percent REAL, mem_usage_bytes INTEGER, mem_limit_bytes INTEGER,
    mem_percent REAL, last_seen_at TEXT NOT NULL
)
"""


def iso(delta_seconds=0):
    return (datetime.now(timezone.utc) - timedelta(seconds=delta_seconds)).isoformat()


def add_row(db_path, **overrides):
    row = {
        "id": "abc", "name": "web", "image": "nginx:1.27", "status": "running",
        "created_at": iso(7200), "started_at": iso(3600),
        "labels": json.dumps({"SECRET_TOKEN": "s3cr3t-value"}),
        "networks": json.dumps(["shop_default"]),
        "is_compose": 1, "compose_project": "shop", "compose_service": "web",
        "cpu_percent": 12.345, "mem_usage_bytes": 50 * 1024 * 1024,
        "mem_limit_bytes": 1024 * 1024 * 1024, "mem_percent": 4.88,
        "last_seen_at": iso(5),
    }
    row.update(overrides)
    with sqlite3.connect(db_path) as conn:
        conn.execute(SCHEMA.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
        cols = ", ".join(row)
        params = ", ".join(f":{k}" for k in row)
        conn.execute(f"INSERT INTO containers ({cols}) VALUES ({params})", row)


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    path = tmp_path / "docker_status.db"
    monkeypatch.setenv("DASHBOARD_DB_PATH", str(path))
    return path


@pytest.fixture
def client():
    return TestClient(app)


def test_no_database_shows_notice(db_path, client):
    response = client.get("/")
    assert response.status_code == 200
    assert "No data yet" in response.text


def test_database_without_table_shows_notice(db_path, client):
    sqlite3.connect(db_path).close()  # empty file, no schema
    assert "No data yet" in client.get("/").text


def test_fresh_data_renders_table(db_path, client):
    add_row(db_path)
    add_row(db_path, id="def", name="worker", status="exited",
            cpu_percent=None, mem_usage_bytes=None, mem_limit_bytes=None, mem_percent=None,
            is_compose=0, compose_project=None, compose_service=None)

    html = client.get("/").text

    assert "2 containers · 1 running" in html
    assert "status-running" in html and "status-exited" in html
    assert "12.3%" in html
    assert "50.0 MiB" in html
    assert "shop / web" in html
    assert "Data is stale" not in html
    assert 'http-equiv="refresh"' in html


def test_old_data_is_marked_stale(db_path, client):
    add_row(db_path, last_seen_at=iso(600))
    assert "Data is stale" in client.get("/").text


def test_labels_are_not_rendered(db_path, client):
    add_row(db_path)
    html = client.get("/").text
    assert "SECRET_TOKEN" not in html
    assert "s3cr3t-value" not in html


def test_container_name_is_html_escaped(db_path, client):
    add_row(db_path, name="<script>alert(1)</script>")
    html = client.get("/").text
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_only_read_requests_allowed(db_path, client):
    assert client.post("/").status_code == 405
    assert client.delete("/").status_code == 405


def test_api_docs_are_disabled(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_database_connection_is_read_only(db_path):
    add_row(db_path)
    conn = _connect_read_only(db_path)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute("DELETE FROM containers")
    conn.close()


def test_static_css_is_served(client):
    response = client.get("/static/css/style.css")
    assert response.status_code == 200
    assert "text/css" in response.headers["content-type"]


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
