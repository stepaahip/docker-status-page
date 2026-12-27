"""
Shared pytest fixtures. pytest loads this file automatically, so every test
module can ask for these fixtures by name without importing them.
"""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app

# The dashboard answers only allowed host names (127.0.0.1 by default), so test
# requests use it instead of TestClient's default "testserver"
BASE_URL = "http://127.0.0.1"

# What the collector and the dashboard agreed on, see contracts/README.md
CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"


def create_db(path):
    """Create the database as the collector does (all tables, empty) unless it exists already."""
    if not path.exists():
        with closing(sqlite3.connect(path)) as conn:
            conn.executescript((CONTRACTS / "schema.sql").read_text())


def drop_table(path, table):
    """A database written by an older collector that did not have this table yet."""
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(f"DROP TABLE {table}")


@pytest.fixture(autouse=True)
def trigger_dir(tmp_path, monkeypatch):
    """Keep every test away from the real db/trigger directory."""
    path = tmp_path / "trigger"
    monkeypatch.setenv("DASHBOARD_TRIGGER_DIR", str(path))
    return path


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    """Path of a temporary database file; the dashboard is pointed at it."""
    path = tmp_path / "docker_status.db"
    monkeypatch.setenv("DASHBOARD_DB_PATH", str(path))
    return path


@pytest.fixture
def client():
    """HTTP client that calls the dashboard app directly, without a server."""
    return TestClient(app, base_url=BASE_URL)
