"""
What the dashboard relies on, checked from the collector's side: the database, the
request/result files and the settings keys (see contracts/README.md).
The frontend checks its side against the same files in its own tests/test_contracts.py.
"""

import json
import logging
import os
from pathlib import Path

import pytest
from docker.errors import NotFound

from app import config, db, logs, settings, trigger
from app.events import parse_event
from app.main import measure_disk_usage, run_once
from tests import test_logs, test_run_once
from tests.test_events import raw_event

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
PROTOCOL = json.loads((CONTRACTS / "file_protocol.json").read_text())
SETTINGS = json.loads((CONTRACTS / "settings.json").read_text())

TABLES = (
    "app_status",
    "containers",
    "events",
    "host_usage",
    "images",
    "metrics_history",
    "networks",
    "ui_settings",
    "volumes",
)
# Written with the current time: fixed in the sample, so that it does not change on every run
CLOCK_COLUMNS = ("last_seen_at", "measured_at", "size_measured_at", "updated_at")
FIXED_TIME = "2026-12-01T12:00:00+00:00"
FIXED_TIME_MS = 1_796_126_400_000  # the same moment, for metrics_history.time_ms

WEB, WORKER, NETWORK, IMAGE = "a" * 64, "c" * 64, "b" * 64, "sha256:" + "1" * 64


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "test.db")
    db.init_schema(connection)
    yield connection
    connection.close()


@pytest.fixture(autouse=True)
def keep_root_log_level():
    """Applying settings changes the root logger level; restore it for the other tests."""
    root = logging.getLogger()
    level = root.level
    yield
    root.setLevel(level)


def check_generated(name, text):
    """Compare with the committed file, or write it when UPDATE_CONTRACTS is set."""
    path = CONTRACTS / name
    if os.environ.get("UPDATE_CONTRACTS"):
        path.write_text(text, encoding="utf-8")
    assert path.read_text(encoding="utf-8") == text, (
        f"contracts/{name} is out of date: check that the dashboard can handle the change, then see "
        "contracts/README.md for how to regenerate it"
    )


# --- Database ------------------------------------------------------------------------


def test_schema(conn):
    rows = conn.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type DESC, name")
    header = "-- Generated from collector/app/db.py, do not edit: see README.md\n\n"
    check_generated("schema.sql", header + "\n\n".join(f"{row['sql']};" for row in rows) + "\n")


def sample_client():
    """A small host that uses every kind of data the collector stores."""
    labels = {"com.docker.compose.project": "shop", "com.docker.compose.service": "web"}
    web = test_run_once.FakeContainer(WEB, "shop-web-1")
    web.attrs.update(
        {
            "Image": IMAGE,
            "RestartCount": 2,
            "HostConfig": {"PidsLimit": 200},
            "Mounts": [
                {"Type": "bind", "Source": "/srv/shop.conf", "Destination": "/etc/shop.conf", "RW": False},
                {"Type": "volume", "Name": "shop_data", "Source": "/x", "Destination": "/data", "RW": True},
            ],
            "NetworkSettings": {
                "Networks": {"shop_default": {}},
                "Ports": {"80/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8080"}]},
            },
        }
    )
    web.attrs["Config"]["Labels"] = labels
    web.attrs["State"]["Health"] = {
        "Status": "unhealthy",
        "FailingStreak": 1,
        "Log": [test_run_once.health_entry(1)],
    }
    worker = test_run_once.FakeContainer(WORKER, "worker", status="exited")
    worker.attrs["State"].update({"ExitCode": 137, "OOMKilled": True, "FinishedAt": "2026-11-23T11:00:00Z"})

    client = test_run_once.FakeClient(
        [web, worker],
        size_rows=[{"Id": WEB, "SizeRw": 2048, "SizeRootFs": 4096}],
        image_rows=[{**test_run_once.image_row(IMAGE), "Labels": {"maintainer": "NGINX"}}],
        volume_rows=[
            {**test_run_once.volume_row("shop_data"), "Labels": labels, "Options": {"o": "password=x"}}
        ],
        networks={
            NETWORK: test_run_once.network(
                "shop_default",
                subnets=[("172.18.0.0/16", "172.18.0.1")],
                containers={
                    WEB: {
                        "Name": "shop-web-1",
                        "IPv4Address": "172.18.0.2/16",
                        "IPv6Address": "",
                        "MacAddress": "02:42:ac:12:00:02",
                    }
                },
                Labels=labels,
                Status={"IPAM": {"Subnets": {"172.18.0.0/16": {"IPsInUse": 4, "DynamicIPsAvailable": 9}}}},
            )
        },
    )
    client.df = lambda: {
        "LayersSize": 5000,
        "Volumes": [{"Name": "shop_data", "UsageData": {"Size": 1024, "RefCount": 1}}],
    }
    return client


def readable(value):
    """JSON columns as JSON, not as an escaped string, so that a diff can be read."""
    return json.loads(value) if isinstance(value, str) and value[:1] in ("{", "[") else value


def test_sample_rows(conn, tmp_path, monkeypatch):
    for name in ("COLLECTOR_MAX_WORKERS", "COLLECTOR_INSPECT_SHOW_SECRETS"):
        monkeypatch.delenv(name, raising=False)
    client = sample_client()
    run_once(client, conn, max_workers=1, collect_size=True)
    assert measure_disk_usage(client, conn)
    for raw in (
        raw_event("start", container_id=WEB, name="shop-web-1"),
        raw_event("health_status: unhealthy", 1_797_000_001_000_000_000, WEB, name="shop-web-1"),
        raw_event("kill", 1_797_000_002_000_000_000, WORKER, name="worker", signal="9"),
        raw_event("die", 1_797_000_003_000_000_000, WORKER, name="worker", exitCode="137"),
    ):
        assert db.insert_event(conn, parse_event(raw))
    manager = settings.SettingsManager(conn, {"COLLECTOR_LOG_LEVEL": "INFO"}, tmp_path)
    manager.apply({"COLLECTOR_INTERVAL_SECONDS": "60", "DASHBOARD_THEME": "dark"})
    conn.commit()

    sample = {}
    for table in TABLES:
        cursor = conn.execute(f"SELECT * FROM {table} ORDER BY 1")
        rows = [{key: readable(row[key]) for key in row.keys()} for row in cursor]
        for row in rows:
            row.update({c: FIXED_TIME for c in CLOCK_COLUMNS if row.get(c) is not None})
            if "time_ms" in row:
                row["time_ms"] = FIXED_TIME_MS
        assert rows, f"the sample has no {table}"
        sample[table] = rows
    check_generated("sample_rows.json", json.dumps(sample, indent=2, ensure_ascii=False) + "\n")


# --- Request and result files ----------------------------------------------------------


def test_file_names_and_timeouts():
    assert trigger.REQUEST_FILENAME == PROTOCOL["refresh"]["request_file"]
    for module, name in ((logs, "logs"), (settings, "settings")):
        assert getattr(module, f"{name.upper()}_SUBDIR") == PROTOCOL[name]["directory"]
        assert module.REQUEST_TTL_SECONDS == PROTOCOL[name]["request_ttl_seconds"]
    assert logs.ALLOWED_LINES | {"all"} == set(PROTOCOL["logs"]["line_choices"])


@pytest.mark.parametrize("name", PROTOCOL["logs"]["requests"])
def test_logs_requests_are_accepted(tmp_path, name):
    data = PROTOCOL["logs"]["requests"][name]
    request = logs.parse_request(test_logs.write_request(tmp_path, data))
    assert request is not None
    assert request.container_id == data.get("container_id", data.get("network_id"))
    assert request.kind == data.get("kind", "logs")
    assert request.lines == data.get("lines")
    assert request.reveal == data.get("reveal", False)


@pytest.mark.parametrize(
    ("name", "client", "max_bytes"),
    [
        ("logs", test_logs.FakeClient(test_logs.FakeContainer([b"old\n1234\n5678\n"])), 7),
        ("inspect", test_logs.FakeClient(inspect={"Config": {"Env": ["DB_PASSWORD=x"]}}), 1000),
        ("error", test_logs.FakeClient(error=NotFound("gone")), 1000),
    ],
)
def test_logs_results(tmp_path, name, client, max_bytes):
    request = PROTOCOL["logs"]["requests"].get(name, PROTOCOL["logs"]["requests"]["logs"])
    path = test_logs.write_request(tmp_path, request)
    logs.handle_request(client, tmp_path, path, max_bytes, show_secrets=True)
    result, expected = test_logs.read_result(tmp_path), PROTOCOL["logs"]["results"][name]
    if name == "inspect":  # the size depends on the text of the mask
        result["bytes"] = expected["bytes"]
    assert result == expected


@pytest.mark.parametrize(
    ("result_name", "changes"),
    [
        ("ok", PROTOCOL["settings"]["requests"]["change_and_reset"]["changes"]),
        ("error", {"COLLECTOR_INTERVAL_SECONDS": "0"}),
    ],
)
def test_settings_request_and_result(conn, tmp_path, result_name, changes):
    manager = settings.SettingsManager(conn, {}, tmp_path)
    manager.directory.mkdir()
    path = test_logs.write_request(manager.directory, {"changes": changes})
    assert settings.parse_request(path) == changes
    manager.handle(path)
    assert test_logs.read_result(manager.directory) == PROTOCOL["settings"]["results"][result_name]


# --- Settings ----------------------------------------------------------------------------


def test_settings_keys():
    assert sorted(settings.COLLECTOR_KEYS) == SETTINGS["collector_keys"]
    assert sorted(settings.DASHBOARD_KEYS) == SETTINGS["dashboard_keys"]
    assert settings.MAX_VALUE_LENGTH == SETTINGS["max_value_length"]


@pytest.mark.parametrize("key", SETTINGS["dashboard_keys"])
def test_dashboard_values_get_the_same_verdict(key):
    for value in SETTINGS["dashboard_values"][key]["valid"]:
        config.check_dashboard_setting(key, value)
    for value in SETTINGS["dashboard_values"][key]["invalid"]:
        with pytest.raises(ValueError, match=key):
            config.check_dashboard_setting(key, value)
