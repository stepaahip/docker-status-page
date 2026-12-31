"""
What the dashboard relies on, checked from its side: the data the collector stores, the
request/result files and the settings keys (see contracts/README.md). The collector
checks its side against the same files in its own tests/test_contracts.py.
"""

import json
import sqlite3
from contextlib import closing

import pytest

from app import db, history, logs, settings, trigger
from tests.conftest import CONTRACTS, create_db

PROTOCOL = json.loads((CONTRACTS / "file_protocol.json").read_text())
SETTINGS = json.loads((CONTRACTS / "settings.json").read_text())
SAMPLE = json.loads((CONTRACTS / "sample_rows.json").read_text())

WEB, WORKER = (row["id"] for row in SAMPLE["containers"])
IMAGE = SAMPLE["images"][0]["id"]


@pytest.fixture
def sample_db(db_path):
    """The database exactly as the collector writes it for its sample host."""
    create_db(db_path)
    with closing(sqlite3.connect(db_path)) as conn, conn:
        for table, rows in SAMPLE.items():
            for row in rows:
                values = [json.dumps(v) if isinstance(v, (dict, list)) else v for v in row.values()]
                columns, marks = ", ".join(row), ", ".join("?" * len(row))
                conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", values)
    return db_path


# --- Database ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        ("/", ["shop-web-1", "worker", "http://127.0.0.1:8080", "killed by OOM"]),
        (
            f"/containers/{WEB}",
            [
                "/srv/shop.conf",  # mounts
                "shop_data",
                "http://127.0.0.1:8080",  # ports
                "curl: (7) Failed to connect",  # healthcheck results
                "172.18.0.2",  # address from the networks table
                "↓ 1000 B",
                "of 200 allowed",
                "com.docker.compose.service",
            ],
        ),
        (f"/containers/{WORKER}", ["exited (137)", "killed by OOM"]),
        ("/images", ["nginx", "on disk: 4.9 KiB"]),
        (f"/images/{IMAGE}", ["maintainer", "shop-web-1", "amd64"]),
        ("/volumes", ["shop_data", "1.0 KiB"]),
        ("/volumes/shop_data", ["password=***", "shop-web-1", "/data"]),
        ("/networks", ["shop_default", "172.18.0.0/16"]),
        ("/networks/shop_default", ["172.18.0.1", "172.18.0.2", "02:42:ac:12:00:02", "shop-web-1"]),
        ("/compose/shop", ["shop-web-1", "shop_default", "shop_data"]),
        ("/settings", ['data-theme="dark"', "COLLECTOR_EVENTS_RETENTION_DAYS"]),
        ("/metrics", ['docker_status_container_pids_limit{name="shop-web-1",id="aaaaaaaaaaaa"} 200']),
    ],
)
def test_pages_show_the_collector_data(sample_db, client, page, expected):
    response = client.get(page)
    assert response.status_code == 200
    assert [text for text in expected if text not in response.text] == []


def test_events_are_read(sample_db):
    # Not through the page: its periods end now, the sample events have a fixed date
    events = db.fetch_events(sample_db)
    assert [(e["action"], e["container_name"]) for e in events] == [
        ("die", "worker"),
        ("kill", "worker"),
        ("health_status", "shop-web-1"),
        ("start", "shop-web-1"),
    ]
    assert events[0]["exit_code"] == 137 and events[1]["signal"] == "9" and events[2]["health"] == "unhealthy"


def test_history_is_read(sample_db):
    # Not through the page either: it shows the last minutes, the sample has a fixed date
    [point] = db.fetch_history(sample_db, WEB, since_ms=0)
    assert (point["running"], point["cpu_percent"], point["net_rx_bytes"]) == (1, 10.0, 1000)
    [stopped] = db.fetch_history(sample_db, WORKER, since_ms=0)
    assert (stopped["running"], stopped["cpu_percent"]) == (0, None)
    cpu = history.build_charts([point], now_ms=point["time_ms"], minutes=5)[0]
    assert cpu.lines[0].now == "10.0%"


def test_collector_settings_status_is_complete(sample_db):
    status = db.fetch_app_status(sample_db, "settings")
    fields = {f["field"].key: f for f in settings.page_fields(settings.load_dashboard_settings(), status)}
    for key in SETTINGS["collector_keys"]:
        assert fields[key]["value"] is not None, key
        assert fields[key]["source"] in ("ui", "env", "default"), key


# --- Request and result files ----------------------------------------------------------


def test_file_names_and_timeouts():
    assert trigger.REQUEST_FILENAME == PROTOCOL["refresh"]["request_file"]
    for module, name in ((logs, "logs"), (settings, "settings")):
        assert getattr(module, f"{name.upper()}_SUBDIR") == PROTOCOL[name]["directory"]
        assert module.REQUEST_TTL_SECONDS == PROTOCOL[name]["request_ttl_seconds"]
    assert [logs.parse_lines(raw) for raw in logs.LINE_CHOICES] == PROTOCOL["logs"]["line_choices"]


@pytest.mark.parametrize("name", PROTOCOL["logs"]["requests"])
def test_logs_requests(trigger_dir, name):
    expected = PROTOCOL["logs"]["requests"][name]
    object_id = expected.get("container_id") or expected["network_id"]
    request_id = logs.create_request(
        trigger_dir,
        object_id,
        expected.get("lines"),
        kind=expected.get("kind", "logs"),
        reveal=expected.get("reveal", False),
    )
    path = trigger_dir / PROTOCOL["logs"]["directory"] / f"{request_id}.request"
    assert json.loads(path.read_text()) == expected


def write_result(trigger_dir, area, name):
    request_id = "0123456789abcdef0123456789abcdef"
    directory = trigger_dir / PROTOCOL[area]["directory"]
    directory.mkdir(parents=True)
    (directory / f"{request_id}.json").write_text(json.dumps(PROTOCOL[area]["results"][name]))
    return request_id


@pytest.mark.parametrize("name", PROTOCOL["logs"]["results"])
def test_logs_results(trigger_dir, name):
    expected = PROTOCOL["logs"]["results"][name]
    result = logs.get_result(trigger_dir, write_result(trigger_dir, "logs", name))
    assert result.state == expected["status"]
    assert result.message == expected.get("message", "")
    assert result.truncated == expected.get("truncated", False)
    assert result.masked == expected.get("masked", 0)
    assert result.revealed == expected.get("revealed", False)
    assert result.reveal_allowed == expected.get("reveal_allowed", False)


def test_settings_request(trigger_dir):
    expected = PROTOCOL["settings"]["requests"]["change_and_reset"]
    request_id = settings.create_request(trigger_dir, settings.check_changes(expected["changes"]))
    path = trigger_dir / PROTOCOL["settings"]["directory"] / f"{request_id}.request"
    assert json.loads(path.read_text()) == expected


@pytest.mark.parametrize("name", PROTOCOL["settings"]["results"])
def test_settings_results(trigger_dir, name):
    expected = PROTOCOL["settings"]["results"][name]
    request_id = write_result(trigger_dir, "settings", name)
    assert settings.take_result(trigger_dir, request_id) == (expected["status"], expected.get("message", ""))


# --- Settings ----------------------------------------------------------------------------


def test_settings_keys():
    by_service = {
        service: sorted(f.key for f in settings.FIELDS if f.service == service)
        for service in ("collector", "dashboard")
    }
    assert by_service == {"collector": SETTINGS["collector_keys"], "dashboard": SETTINGS["dashboard_keys"]}
    assert settings.MAX_VALUE_LENGTH == SETTINGS["max_value_length"]


@pytest.mark.parametrize("key", SETTINGS["dashboard_keys"])
def test_dashboard_values_get_the_same_verdict(key):
    for value in SETTINGS["dashboard_values"][key]["valid"]:
        assert settings.check_changes({key: value}) == {key: value}
    for value in SETTINGS["dashboard_values"][key]["invalid"]:
        with pytest.raises(ValueError, match=key):
            settings.check_changes({key: value})
