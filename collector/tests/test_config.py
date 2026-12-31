"""Tests for environment-based settings in app.config."""

from pathlib import Path

import pytest

from app import config


def test_defaults(monkeypatch):
    for name in (
        "COLLECTOR_DB_PATH",
        "COLLECTOR_INTERVAL_SECONDS",
        "COLLECTOR_MAX_WORKERS",
        "COLLECTOR_LOG_LEVEL",
    ):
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


@pytest.mark.parametrize(
    "value, expected",
    [
        (None, True),
        ("true", True),
        ("1", True),
        ("YES", True),
        ("false", False),
        ("0", False),
        ("off", False),
    ],
)
def test_collect_size_flag(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("COLLECTOR_COLLECT_SIZE", raising=False)
    else:
        monkeypatch.setenv("COLLECTOR_COLLECT_SIZE", value)
    assert config.get_collect_size() is expected


def test_collect_size_invalid(monkeypatch):
    monkeypatch.setenv("COLLECTOR_COLLECT_SIZE", "maybe")
    with pytest.raises(ValueError, match="COLLECTOR_COLLECT_SIZE"):
        config.get_collect_size()


@pytest.mark.parametrize(("value", "expected"), [(None, False), ("", False), ("true", True), ("off", False)])
def test_inspect_show_secrets_flag(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("COLLECTOR_INSPECT_SHOW_SECRETS", raising=False)
    else:
        monkeypatch.setenv("COLLECTOR_INSPECT_SHOW_SECRETS", value)
    assert config.get_inspect_show_secrets() is expected


def test_inspect_show_secrets_invalid(monkeypatch):
    monkeypatch.setenv("COLLECTOR_INSPECT_SHOW_SECRETS", "please")
    with pytest.raises(ValueError, match="COLLECTOR_INSPECT_SHOW_SECRETS"):
        config.get_inspect_show_secrets()


def test_logs_max_bytes(monkeypatch):
    monkeypatch.delenv("COLLECTOR_LOGS_MAX_MB", raising=False)
    assert config.get_logs_max_bytes() == 50 * 1024 * 1024
    monkeypatch.setenv("COLLECTOR_LOGS_MAX_MB", "5")
    assert config.get_logs_max_bytes() == 5 * 1024 * 1024


def test_disk_usage_interval(monkeypatch):
    monkeypatch.delenv("COLLECTOR_DISK_USAGE_INTERVAL_SECONDS", raising=False)
    assert config.get_disk_usage_interval_seconds() == 300
    monkeypatch.setenv("COLLECTOR_DISK_USAGE_INTERVAL_SECONDS", "0")
    with pytest.raises(ValueError):
        config.get_disk_usage_interval_seconds()


def test_history_minutes():
    assert config.get_history_minutes({}) == 60
    assert config.get_history_minutes({"COLLECTOR_HISTORY_MINUTES": "0"}) == 0  # off
    assert config.get_history_minutes({"COLLECTOR_HISTORY_MINUTES": "1440"}) == 1440


def test_build_info_defaults_to_dev(monkeypatch):
    for name in ("APP_VERSION", "GIT_COMMIT", "BUILD_DATE"):
        monkeypatch.delenv(name, raising=False)
    assert config.get_build_info() == {"version": "dev", "revision": "", "build_date": ""}


def test_build_info_from_environment(monkeypatch):
    monkeypatch.setenv("APP_VERSION", " 1.2.3 ")
    monkeypatch.setenv("GIT_COMMIT", "abc1234")
    monkeypatch.setenv("BUILD_DATE", "2026-11-29T10:00:00Z")
    assert config.get_build_info() == {
        "version": "1.2.3",
        "revision": "abc1234",
        "build_date": "2026-11-29T10:00:00Z",
    }
