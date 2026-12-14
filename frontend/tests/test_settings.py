"""Settings page: shows effective values and sources, sends changes to the collector as request files."""

import json
import sqlite3
from contextlib import closing

import pytest

from app import settings as app_settings
from tests.test_routes import add_row

HEADERS = {"X-Requested-By": "dashboard"}
REQUEST_ID = "0123456789abcdef0123456789abcdef"

# What the collector publishes in app_status (collector/app/settings.py)
COLLECTOR_STATUS = {
    "fields": {
        "COLLECTOR_INTERVAL_SECONDS": {"value": "60", "env": "30", "ui": "60", "source": "ui"},
        "COLLECTOR_LOG_LEVEL": {"value": "INFO", "env": None, "ui": None, "source": "default"},
        "COLLECTOR_COLLECT_SIZE": {"value": "true", "env": "true", "ui": None, "source": "env"},
        "COLLECTOR_DISK_USAGE_INTERVAL_SECONDS": {
            "value": "300",
            "env": None,
            "ui": None,
            "source": "default",
        },
        "COLLECTOR_LOGS_MAX_MB": {"value": "50", "env": None, "ui": None, "source": "default"},
    },
    "read_only": {"COLLECTOR_MAX_WORKERS": "8", "COLLECTOR_INSPECT_SHOW_SECRETS": "false"},
    "error": None,
}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in app_settings.DASHBOARD_KEYS:
        monkeypatch.delenv(key, raising=False)


def save(db_path, ui=None, status=None):
    """Write what the collector would write: saved web values and its published status."""
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS ui_settings (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS app_status (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)"
        )
        for key, value in (ui or {}).items():
            conn.execute("INSERT INTO ui_settings VALUES (?, ?, 'now')", (key, value))
        if status is not None:
            conn.execute("INSERT INTO app_status VALUES ('settings', ?, 'now')", (json.dumps(status),))


def requests_dir(trigger_dir):
    return trigger_dir / app_settings.SETTINGS_SUBDIR


# --- Page ---------------------------------------------------------------------------


def test_settings_button_in_the_header(db_path, client):
    add_row(db_path)
    html = client.get("/").text
    actions = html[html.index('<div class="header-actions">') :]
    assert actions.index('href="/settings"') < actions.index('href="/metrics"')


def test_page_before_the_collector_published_its_settings(db_path, client):
    add_row(db_path)
    response = client.get("/settings")
    assert response.status_code == 200
    html = response.text
    assert "The collector has not published its settings yet" in html
    assert 'id="setting-DASHBOARD_THEME"' in html
    # Collector settings cannot be edited until it runs
    collector_input = html[html.index('id="setting-COLLECTOR_INTERVAL_SECONDS"') :].split(">")[0]
    assert "disabled" in collector_input
    # No auto-refresh: it would reset half-edited fields
    assert 'http-equiv="refresh"' not in html


def test_page_works_without_any_data(client):
    assert client.get("/settings").status_code == 200


def test_page_shows_values_and_sources(db_path, client, monkeypatch):
    monkeypatch.setenv("DASHBOARD_REFRESH_SECONDS", "45")
    add_row(db_path)
    save(db_path, ui={"DASHBOARD_THEME": "dark"}, status=COLLECTOR_STATUS)
    html = client.get("/settings").text

    def row(key):
        start = html.index(f'id="setting-{key}"')
        return html[start : html.index("</tr>", start)]

    assert 'data-initial="dark"' in row("DASHBOARD_THEME")
    assert "Settings page</span>" in row("DASHBOARD_THEME")
    assert "Reset to default" in row("DASHBOARD_THEME")  # not set in .env
    assert ".env</span>" in row("DASHBOARD_REFRESH_SECONDS")
    assert 'value="45"' in row("DASHBOARD_REFRESH_SECONDS")
    assert "default</span>" in row("DASHBOARD_STALE_AFTER_SECONDS")
    assert 'value="60"' in row("COLLECTOR_INTERVAL_SECONDS")
    assert "Reset to .env" in row("COLLECTOR_INTERVAL_SECONDS")  # 30 in .env
    assert "Reset" not in row("COLLECTOR_LOG_LEVEL")
    assert "Reset all to .env" in html
    # Infrastructure and security settings are shown, not editable
    assert "COLLECTOR_INSPECT_SHOW_SECRETS" in html
    assert "DASHBOARD_ALLOWED_HOSTS" in html
    assert 'id="setting-COLLECTOR_INSPECT_SHOW_SECRETS"' not in html


def test_collector_error_is_shown(db_path, client):
    save(db_path, status={**COLLECTOR_STATUS, "error": "Values saved on the Settings page are ignored: X"})
    assert "Values saved on the Settings page are ignored: X" in client.get("/settings").text


# --- Saved dashboard values on every page ----------------------------------------------------


def test_saved_dashboard_values_apply_to_every_page(db_path, client):
    add_row(db_path)
    save(db_path, ui={"DASHBOARD_THEME": "dark", "DASHBOARD_REFRESH_SECONDS": "15"})
    for path in ("/", "/images", "/about"):
        html = client.get(path).text
        assert '<html lang="en" data-theme="dark">' in html
    assert '<meta http-equiv="refresh" content="15">' in client.get("/").text


def test_saved_value_overrides_the_environment(db_path, client, monkeypatch):
    monkeypatch.setenv("DASHBOARD_THEME", "dark")
    add_row(db_path)
    save(db_path, ui={"DASHBOARD_THEME": "system"})
    assert '<html lang="en">' in client.get("/").text


def test_saved_values_that_do_not_fit_are_ignored(db_path, client, monkeypatch):
    monkeypatch.setenv("DASHBOARD_THEME", "dark")
    add_row(db_path)
    save(db_path, ui={"DASHBOARD_THEME": "light", "DASHBOARD_REFRESH_SECONDS": "-1"})
    # All saved values are ignored, the .env values apply, the page does not break
    assert '<html lang="en" data-theme="dark">' in client.get("/").text
    html = client.get("/settings").text
    assert "Dashboard values saved on the Settings page are ignored" in html
    assert "DASHBOARD_REFRESH_SECONDS must be greater than 0" in html
    # Each ignored value is shown next to its field, with a reset button
    row = html[html.index('id="setting-DASHBOARD_REFRESH_SECONDS"') :]
    row = row[: row.index("</tr>")]
    assert '<span class="mono">-1</span> ignored' in row
    assert "Reset to default" in row


# --- Changes -------------------------------------------------------------------------


def test_change_needs_the_header(client, trigger_dir):
    response = client.post("/settings", json={"changes": {"DASHBOARD_THEME": "dark"}})
    assert response.status_code == 403
    assert not requests_dir(trigger_dir).exists()


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({}, "No changes"),
        ({"COLLECTOR_INSPECT_SHOW_SECRETS": "true"}, "cannot be changed on the Settings page"),
        ({"DASHBOARD_ALLOWED_HOSTS": "*"}, "cannot be changed on the Settings page"),
        ({"DASHBOARD_THEME": "blue"}, "DASHBOARD_THEME must be one of light, dark, system"),
        ({"DASHBOARD_REFRESH_SECONDS": "0"}, "must be greater than 0"),
        ({"COLLECTOR_INTERVAL_SECONDS": "  "}, "enter a value or use Reset"),
    ],
)
def test_invalid_changes_are_refused(client, trigger_dir, changes, message):
    response = client.post("/settings", json={"changes": changes}, headers=HEADERS)
    assert response.status_code == 400
    assert message in response.json()["detail"]
    assert not list(requests_dir(trigger_dir).glob("*.request"))


def test_change_becomes_a_request_for_the_collector(client, trigger_dir):
    changes = {"COLLECTOR_INTERVAL_SECONDS": " 60 ", "DASHBOARD_THEME": None}
    response = client.post("/settings", json={"changes": changes}, headers=HEADERS)
    assert response.status_code == 202
    request_id = response.json()["request_id"]
    request = json.loads((requests_dir(trigger_dir) / f"{request_id}.request").read_text())
    # Collector values are checked by the collector; the dashboard only trims them
    assert request == {"changes": {"COLLECTOR_INTERVAL_SECONDS": "60", "DASHBOARD_THEME": None}}


def test_too_many_waiting_requests(client):
    for _ in range(app_settings.MAX_PENDING_REQUESTS):
        client.post("/settings", json={"changes": {"DASHBOARD_THEME": "dark"}}, headers=HEADERS)
    response = client.post("/settings", json={"changes": {"DASHBOARD_THEME": "dark"}}, headers=HEADERS)
    assert response.status_code == 429


def test_result_of_a_request(client, trigger_dir):
    directory = requests_dir(trigger_dir)
    directory.mkdir(parents=True)
    (directory / f"{REQUEST_ID}.request").write_text("{}")
    assert client.get(f"/settings/requests/{REQUEST_ID}").status_code == 202

    (directory / f"{REQUEST_ID}.request").unlink()
    (directory / f"{REQUEST_ID}.json").write_text(json.dumps({"status": "error", "message": "Nope"}))
    response = client.get(f"/settings/requests/{REQUEST_ID}")
    assert response.status_code == 200
    assert response.json() == {"state": "error", "message": "Nope"}
    # Shown once
    assert client.get(f"/settings/requests/{REQUEST_ID}").status_code == 404

    (directory / f"{REQUEST_ID}.json").write_text(json.dumps({"status": "ok"}))
    assert client.get(f"/settings/requests/{REQUEST_ID}").json() == {"state": "ok", "message": ""}


@pytest.mark.parametrize("request_id", ["unknown", "../../etc/passwd", "f" * 32])
def test_unknown_requests(client, request_id):
    assert client.get(f"/settings/requests/{request_id}").status_code == 404
