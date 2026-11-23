"""Tests for environment-based settings in app.config."""

from pathlib import Path

import pytest

from app import config


def test_defaults(monkeypatch):
    for name in ("COLLECTOR_DB_PATH", "COLLECTOR_INTERVAL_SECONDS",
                 "COLLECTOR_MAX_WORKERS", "COLLECTOR_LOG_LEVEL"):
        monkeypatch.delenv(name, raising=False)

    assert config.get_db_path() == config.DEFAULT_DB_PATH
    assert config.get_interval_seconds() == 30
    assert config.get_max_workers() == 8
    assert config.get_log_level() == "INFO"


def test_overrides(monkeypatch):
    monkeypatch.setenv("COLLECTOR_DB_PATH", "/tmp/x.db")
    monkeypatch.setenv("COLLECTOR_INTERVAL_SECONDS", "5")
    monkeypatch.setenv("COLLECTOR_MAX_WORKERS", "3")
    monkeypatch.setenv("COLLECTOR_LOG_LEVEL", "debug")

    assert config.get_db_path() == Path("/tmp/x.db")
    assert config.get_interval_seconds() == 5
    assert config.get_max_workers() == 3
    assert config.get_log_level() == "DEBUG"


@pytest.mark.parametrize("value", ["abc", "0", "-5", "1.5"])
def test_invalid_interval_fails_clearly(monkeypatch, value):
    monkeypatch.setenv("COLLECTOR_INTERVAL_SECONDS", value)
    with pytest.raises(ValueError, match="COLLECTOR_INTERVAL_SECONDS"):
        config.get_interval_seconds()
