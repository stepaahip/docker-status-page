"""Settings page: environment as the base, saved web values as overrides (app/settings.py)."""

import json
import logging
import os
import threading
import time

import pytest

from app import db, healthcheck
from app import settings as s
from app.main import wait_for_next_pass

REQUEST_ID = "0123456789abcdef0123456789abcdef"
ENV = {"COLLECTOR_INTERVAL_SECONDS": "30", "COLLECTOR_LOG_LEVEL": "INFO"}


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "test.db")
    db.init_schema(connection)
    yield connection
    connection.close()


@pytest.fixture(autouse=True)
def keep_root_log_level():
    """apply() changes the root logger level; restore it for the other tests."""
    root = logging.getLogger()
    level = root.level
    yield
    root.setLevel(level)


def make_manager(conn, tmp_path, env=None):
    manager = s.SettingsManager(conn, ENV if env is None else env, tmp_path / "trigger")
    manager.load_saved()
    return manager


def write_request(tmp_path, changes, request_id=REQUEST_ID):
    directory = tmp_path / "trigger" / s.SETTINGS_SUBDIR
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{request_id}.request"
    path.write_text(json.dumps({"changes": changes}), encoding="utf-8")
    return path


def read_result(tmp_path, request_id=REQUEST_ID):
    path = tmp_path / "trigger" / s.SETTINGS_SUBDIR / f"{request_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def published_status(conn):
    row = conn.execute("SELECT value FROM app_status WHERE key = 'settings'").fetchone()
    return json.loads(row["value"])


# --- Building the settings with the start-up rules ----------------------------------


def test_load_runtime_defaults():
    runtime = s.load_runtime({})
    assert runtime == s.RuntimeSettings(30, "INFO", True, 300, 50, 7, 60)
    assert runtime.logs_max_bytes == 50 * 1024 * 1024
    assert runtime.display()["COLLECTOR_COLLECT_SIZE"] == "true"


def test_overrides_win_over_the_environment():
    runtime = s.check_overrides(ENV, {"COLLECTOR_INTERVAL_SECONDS": "60", "COLLECTOR_LOG_LEVEL": "debug"})
    assert runtime.interval_seconds == 60
    assert runtime.log_level == "DEBUG"


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"COLLECTOR_INTERVAL_SECONDS": "0"}, "COLLECTOR_INTERVAL_SECONDS must be greater than 0"),
        ({"COLLECTOR_INTERVAL_SECONDS": "soon"}, "must be an integer"),
        ({"COLLECTOR_LOG_LEVEL": "LOUD"}, "COLLECTOR_LOG_LEVEL must be one of DEBUG, INFO, WARNING, ERROR"),
        ({"COLLECTOR_COLLECT_SIZE": "maybe"}, "COLLECTOR_COLLECT_SIZE must be true or false"),
        ({"COLLECTOR_HISTORY_MINUTES": "-1"}, "COLLECTOR_HISTORY_MINUTES must be between 0 .off. and 1440"),
        ({"COLLECTOR_HISTORY_MINUTES": "1441"}, "COLLECTOR_HISTORY_MINUTES must be between 0 .off. and 1440"),
        ({"COLLECTOR_HISTORY_MINUTES": "hour"}, "must be an integer"),
        ({"DASHBOARD_THEME": "blue"}, "DASHBOARD_THEME must be one of light, dark, system"),
        ({"DASHBOARD_REFRESH_SECONDS": "-5"}, "DASHBOARD_REFRESH_SECONDS must be greater than 0"),
        ({"COLLECTOR_INSPECT_SHOW_SECRETS": "true"}, "cannot be changed on the Settings page"),
    ],
)
def test_invalid_overrides_are_rejected_with_the_start_up_message(overrides, message):
    with pytest.raises(ValueError, match=message):
        s.check_overrides(ENV, overrides)


def test_source_of_a_value():
    env = {"COLLECTOR_INTERVAL_SECONDS": "30", "COLLECTOR_LOG_LEVEL": " "}
    overrides = {"COLLECTOR_COLLECT_SIZE": "false"}
    assert s.source_of("COLLECTOR_INTERVAL_SECONDS", env, overrides) == "env"
    assert s.source_of("COLLECTOR_LOG_LEVEL", env, overrides) == "default"  # empty = not set
    assert s.source_of("COLLECTOR_COLLECT_SIZE", env, overrides) == "ui"


# --- Request files ------------------------------------------------------------------


def test_parse_valid_request(tmp_path):
    path = write_request(tmp_path, {"COLLECTOR_INTERVAL_SECONDS": " 60 ", "DASHBOARD_THEME": None})
    assert s.parse_request(path) == {"COLLECTOR_INTERVAL_SECONDS": "60", "DASHBOARD_THEME": None}


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"COLLECTOR_INSPECT_SHOW_SECRETS": "true"},  # not editable on the page
        {"COLLECTOR_DB_PATH": "/etc/passwd"},
        {"COLLECTOR_INTERVAL_SECONDS": 60},  # values are strings
        {"COLLECTOR_INTERVAL_SECONDS": ""},
        {"COLLECTOR_INTERVAL_SECONDS": "6" * 40},
        {"DASHBOARD_THEME": "<script>"},
        {"COLLECTOR_LOG_LEVEL": "INFO\nERROR"},
    ],
)
def test_invalid_requests_are_refused(tmp_path, changes):
    assert s.parse_request(write_request(tmp_path, changes)) is None


def test_request_with_wrong_name_or_content_is_refused(tmp_path):
    assert s.parse_request(write_request(tmp_path, {"DASHBOARD_THEME": "dark"}, "../x")) is None
    path = write_request(tmp_path, {"DASHBOARD_THEME": "dark"})
    path.write_text('["not", "an", "object"]', encoding="utf-8")
    assert s.parse_request(path) is None


# --- Start-up ---------------------------------------------------------------------


def test_start_without_saved_values_uses_the_environment(conn, tmp_path):
    manager = make_manager(conn, tmp_path)
    assert manager.current.interval_seconds == 30
    status = published_status(conn)
    assert status["error"] is None
    assert status["fields"]["COLLECTOR_INTERVAL_SECONDS"] == {
        "value": "30",
        "env": "30",
        "ui": None,
        "source": "env",
        "ignored": None,
    }
    assert status["fields"]["COLLECTOR_LOGS_MAX_MB"]["source"] == "default"
    assert status["read_only"].keys() == {"COLLECTOR_MAX_WORKERS", "COLLECTOR_INSPECT_SHOW_SECRETS"}


def test_saved_values_are_applied_at_start(conn, tmp_path):
    with conn:
        db.save_ui_settings(conn, {"COLLECTOR_INTERVAL_SECONDS": "120"}, "2026-12-15T00:00:00Z")
    manager = make_manager(conn, tmp_path)
    assert manager.current.interval_seconds == 120
    field = published_status(conn)["fields"]["COLLECTOR_INTERVAL_SECONDS"]
    assert field == {"value": "120", "env": "30", "ui": "120", "source": "ui", "ignored": None}


def test_saved_values_that_no_longer_fit_are_all_ignored(conn, tmp_path, caplog):
    with conn:
        db.save_ui_settings(
            conn,
            {"COLLECTOR_INTERVAL_SECONDS": "120", "COLLECTOR_LOG_LEVEL": "LOUD"},
            "2026-12-15T00:00:00Z",
        )
    with caplog.at_level(logging.ERROR):
        manager = make_manager(conn, tmp_path)
    # None of them applies, the collector keeps running with the environment
    assert manager.current.interval_seconds == 30
    assert "Saved settings ignored" in caplog.text
    status = published_status(conn)
    assert "COLLECTOR_LOG_LEVEL must be one of" in status["error"]
    assert status["fields"]["COLLECTOR_INTERVAL_SECONDS"]["source"] == "env"
    # Shown next to the fields, so each can be reset
    assert status["fields"]["COLLECTOR_LOG_LEVEL"]["ignored"] == "LOUD"
    assert status["fields"]["COLLECTOR_INTERVAL_SECONDS"]["ignored"] == "120"
    # The rows stay, so the page can show and fix them
    assert db.fetch_ui_settings(conn)["COLLECTOR_LOG_LEVEL"] == "LOUD"


def test_saved_dashboard_values_do_not_affect_the_collector_at_start(conn, tmp_path):
    """An invalid dashboard value is the dashboard's problem: the collector settings still apply."""
    with conn:
        db.save_ui_settings(
            conn,
            {"COLLECTOR_INTERVAL_SECONDS": "120", "DASHBOARD_THEME": "blue"},
            "2026-12-15T00:00:00Z",
        )
    manager = make_manager(conn, tmp_path)
    assert manager.current.interval_seconds == 120
    assert published_status(conn)["error"] is None


def test_invalid_environment_still_stops_the_collector(conn, tmp_path):
    with pytest.raises(ValueError, match="COLLECTOR_INTERVAL_SECONDS"):
        s.SettingsManager(conn, {"COLLECTOR_INTERVAL_SECONDS": "x"}, tmp_path)


# --- Changes from the page ---------------------------------------------------------------


def test_change_is_saved_applied_published_and_logged(conn, tmp_path, caplog):
    manager = make_manager(conn, tmp_path)
    write_request(tmp_path, {"COLLECTOR_INTERVAL_SECONDS": "60", "COLLECTOR_LOG_LEVEL": "DEBUG"})
    with caplog.at_level(logging.WARNING):
        assert manager.process_requests() is True
        # Applied without a restart (checked here: caplog restores the level afterwards)
        assert logging.getLogger().level == logging.DEBUG

    assert read_result(tmp_path) == {"status": "ok"}
    assert manager.current.interval_seconds == 60
    assert db.fetch_ui_settings(conn) == {"COLLECTOR_INTERVAL_SECONDS": "60", "COLLECTOR_LOG_LEVEL": "DEBUG"}
    assert manager.overrides == {"COLLECTOR_INTERVAL_SECONDS": "60", "COLLECTOR_LOG_LEVEL": "DEBUG"}
    assert published_status(conn)["fields"]["COLLECTOR_INTERVAL_SECONDS"]["source"] == "ui"
    assert "COLLECTOR_INTERVAL_SECONDS: 30 -> 60" in caplog.text
    assert "COLLECTOR_LOG_LEVEL: INFO -> DEBUG" in caplog.text
    # The request is gone
    assert not list((tmp_path / "trigger" / s.SETTINGS_SUBDIR).glob("*.request"))


def test_dashboard_values_are_checked_and_stored(conn, tmp_path, caplog):
    manager = make_manager(conn, tmp_path)
    write_request(tmp_path, {"DASHBOARD_THEME": "dark"})
    with caplog.at_level(logging.WARNING):
        manager.process_requests()
    assert db.fetch_ui_settings(conn) == {"DASHBOARD_THEME": "dark"}
    assert "DASHBOARD_THEME: .env -> dark" in caplog.text


def test_invalid_change_is_rejected_and_nothing_is_saved(conn, tmp_path):
    manager = make_manager(conn, tmp_path)
    write_request(tmp_path, {"COLLECTOR_INTERVAL_SECONDS": "60", "DASHBOARD_THEME": "blue"})
    assert manager.process_requests() is False
    result = read_result(tmp_path)
    assert result["status"] == "error"
    assert "DASHBOARD_THEME must be one of light, dark, system" in result["message"]
    # All or nothing: the valid interval is not saved either
    assert db.fetch_ui_settings(conn) == {}
    assert manager.current.interval_seconds == 30


def test_reset_to_env_removes_the_override(conn, tmp_path):
    manager = make_manager(conn, tmp_path)
    write_request(tmp_path, {"COLLECTOR_INTERVAL_SECONDS": "60"})
    manager.process_requests()
    write_request(tmp_path, {"COLLECTOR_INTERVAL_SECONDS": None}, "f" * 32)
    manager.process_requests()
    assert db.fetch_ui_settings(conn) == {}
    assert manager.current.interval_seconds == 30
    assert published_status(conn)["fields"]["COLLECTOR_INTERVAL_SECONDS"]["source"] == "env"


def test_ignored_values_must_be_fixed_before_other_changes(conn, tmp_path):
    with conn:
        db.save_ui_settings(conn, {"COLLECTOR_LOG_LEVEL": "LOUD"}, "2026-12-15T00:00:00Z")
    manager = make_manager(conn, tmp_path)

    # Another change cannot silently drop or apply the broken saved value
    write_request(tmp_path, {"COLLECTOR_INTERVAL_SECONDS": "60"})
    manager.process_requests()
    assert "COLLECTOR_LOG_LEVEL" in read_result(tmp_path)["message"]

    # Resetting it fixes the settings and clears the error
    write_request(tmp_path, {"COLLECTOR_LOG_LEVEL": None, "COLLECTOR_INTERVAL_SECONDS": "60"}, "e" * 32)
    assert manager.process_requests() is True
    assert manager.current.interval_seconds == 60
    assert published_status(conn)["error"] is None


def test_invalid_request_file_is_deleted_without_a_result(conn, tmp_path):
    manager = make_manager(conn, tmp_path)
    path = write_request(tmp_path, {"COLLECTOR_DB_PATH": "/tmp/x"})
    assert manager.process_requests() is False
    assert not path.exists()
    assert not (path.parent / f"{REQUEST_ID}.json").exists()


def test_cleanup_removes_stale_files(conn, tmp_path):
    manager = make_manager(conn, tmp_path)
    directory = tmp_path / "trigger" / s.SETTINGS_SUBDIR
    directory.mkdir(parents=True)
    old_result = directory / f"{REQUEST_ID}.json"
    old_result.write_text("{}")
    long_ago = time.time() - 3600
    os.utime(old_result, (long_ago, long_ago))
    manager.cleanup()
    assert not old_result.exists()


# --- Applied while the collector runs -----------------------------------------------------


def test_shorter_interval_applies_to_the_current_wait(conn, tmp_path):
    manager = make_manager(conn, tmp_path)
    timer = threading.Timer(0.1, write_request, args=(tmp_path, {"COLLECTOR_INTERVAL_SECONDS": "1"}))
    timer.start()
    started = time.monotonic()
    wait_for_next_pass(threading.Event(), 30, tmp_path / "trigger", poll_seconds=0.05, settings=manager)
    timer.join()
    assert time.monotonic() - started < 3


def test_health_check_uses_the_interval_written_by_the_collector(tmp_path, monkeypatch):
    """An interval of 600 s set on the page: 10 minutes without a pass are still healthy."""
    beat = tmp_path / "heartbeat"
    beat.write_text("600", encoding="utf-8")
    old = time.time() - 900
    os.utime(beat, (old, old))
    monkeypatch.setenv("COLLECTOR_HEARTBEAT_FILE", str(beat))
    monkeypatch.setenv("COLLECTOR_INTERVAL_SECONDS", "30")
    assert healthcheck.main() == 0  # limit 3 x 600 s
    beat.write_text("", encoding="utf-8")  # old collector: the environment value applies
    os.utime(beat, (old, old))
    assert healthcheck.main() == 1
