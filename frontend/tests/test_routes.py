"""Dashboard tests with a temporary SQLite file shaped like the collector's DB."""

import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

from app.db import _connect_read_only

# Same columns as the collector's `containers` table
SCHEMA = """
CREATE TABLE containers (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, image TEXT, status TEXT,
    created_at TEXT, started_at TEXT, labels TEXT NOT NULL, networks TEXT NOT NULL,
    is_compose INTEGER NOT NULL, compose_project TEXT, compose_service TEXT,
    cpu_percent REAL, mem_usage_bytes INTEGER, mem_limit_bytes INTEGER,
    mem_percent REAL, last_seen_at TEXT NOT NULL,
    mounts TEXT NOT NULL DEFAULT '[]', size_rw_bytes INTEGER, size_root_fs_bytes INTEGER,
    health TEXT, exit_code INTEGER, finished_at TEXT,
    restart_count INTEGER NOT NULL DEFAULT 0, oom_killed INTEGER NOT NULL DEFAULT 0,
    ports TEXT NOT NULL DEFAULT '[]', image_id TEXT,
    health_log TEXT NOT NULL DEFAULT '[]', health_failing_streak INTEGER NOT NULL DEFAULT 0,
    net_rx_bytes INTEGER, net_tx_bytes INTEGER, block_read_bytes INTEGER, block_write_bytes INTEGER,
    pids INTEGER, pids_limit INTEGER
)
"""

# Same columns as the collector's `images` table
IMAGES_SCHEMA = """
CREATE TABLE IF NOT EXISTS images (
    id TEXT PRIMARY KEY, tags TEXT NOT NULL, digests TEXT NOT NULL, created_at TEXT,
    size_bytes INTEGER, labels TEXT NOT NULL, architecture TEXT, os TEXT, last_seen_at TEXT NOT NULL,
    command TEXT, working_dir TEXT
)
"""


def iso(delta_seconds=0):
    return (datetime.now(timezone.utc) - timedelta(seconds=delta_seconds)).isoformat()


def add_row(db_path, **overrides):
    row = {
        "id": "abc",
        "name": "web",
        "image": "nginx:1.27",
        "status": "running",
        "created_at": iso(7200),
        "started_at": iso(3600),
        "labels": json.dumps({"SECRET_TOKEN": "s3cr3t-value"}),
        "networks": json.dumps(["shop_default"]),
        "is_compose": 1,
        "compose_project": "shop",
        "compose_service": "web",
        "cpu_percent": 12.345,
        "mem_usage_bytes": 50 * 1024 * 1024,
        "mem_limit_bytes": 1024 * 1024 * 1024,
        "mem_percent": 4.88,
        "last_seen_at": iso(5),
        "mounts": json.dumps(
            [
                {
                    "type": "bind",
                    "name": None,
                    "source": "/srv/shop/nginx.conf",
                    "destination": "/etc/nginx/nginx.conf",
                    "read_only": True,
                },
                {
                    "type": "volume",
                    "name": "shop_static",
                    "source": None,
                    "destination": "/usr/share/nginx/html",
                    "read_only": False,
                },
            ]
        ),
        "size_rw_bytes": 2048,
        "size_root_fs_bytes": 200 * 1024 * 1024,
        "health": "healthy",
        "exit_code": 0,
        "finished_at": None,
        "restart_count": 0,
        "oom_killed": 0,
        "ports": json.dumps(
            [
                {"container_port": 80, "protocol": "tcp", "host_ip": "0.0.0.0", "host_port": 8080},
                {"container_port": 80, "protocol": "tcp", "host_ip": "::", "host_port": 8080},
            ]
        ),
        "image_id": "sha256:" + "1" * 64,
    }
    row.update(overrides)
    # closing() closes the connection; `with conn` alone only commits the transaction
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute(SCHEMA.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
        cols = ", ".join(row)
        params = ", ".join(f":{k}" for k in row)
        conn.execute(f"INSERT INTO containers ({cols}) VALUES ({params})", row)


def test_no_database_shows_notice(db_path, client):
    response = client.get("/")
    assert response.status_code == 200
    assert "No data yet" in response.text


def test_database_without_table_shows_notice(db_path, client):
    sqlite3.connect(db_path).close()  # empty file, no schema
    assert "No data yet" in client.get("/").text


def test_fresh_data_renders_table(db_path, client):
    add_row(db_path)
    add_row(
        db_path,
        id="def",
        name="worker",
        status="exited",
        cpu_percent=None,
        mem_usage_bytes=None,
        mem_limit_bytes=None,
        mem_percent=None,
        is_compose=0,
        compose_project=None,
        compose_service=None,
    )

    html = client.get("/").text

    assert "2 containers · 1 running" in html
    assert "status-running" in html and "status-exited" in html
    assert "12.3%" in html
    assert "50.0 MiB" in html
    assert 'href="/compose/shop">shop</a> / web' in html
    assert "Data is stale" not in html
    assert 'http-equiv="refresh"' in html


def test_old_data_is_marked_stale(db_path, client):
    add_row(db_path, last_seen_at=iso(600))
    assert "Data is stale" in client.get("/").text


def test_labels_not_in_main_table(db_path, client):
    add_row(db_path)
    html = client.get("/").text
    assert "SECRET_TOKEN" not in html
    assert "s3cr3t-value" not in html


def test_old_schema_without_new_columns_shows_notice(db_path, client):
    """Collector not upgraded yet: no crash, just 'No data yet'."""
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute("CREATE TABLE containers (id TEXT PRIMARY KEY, name TEXT)")
    assert "No data yet" in client.get("/").text


def test_container_detail_page(db_path, client):
    add_row(db_path)
    response = client.get("/containers/abc")
    html = response.text

    assert response.status_code == 200
    assert "nginx:1.27" in html
    assert "/srv/shop/nginx.conf" in html  # bind mount host path
    assert "shop_static" in html  # volume name
    assert "read-only" in html
    assert "2.0 KiB" in html and "200.0 MiB" in html
    # Labels are shown in full on the detail page (owner's decision)
    assert "SECRET_TOKEN" in html and "s3cr3t-value" in html
    assert 'href="/networks/shop_default"' in html


def test_unknown_container_is_404(db_path, client):
    add_row(db_path)
    response = client.get("/containers/does-not-exist")
    assert response.status_code == 404
    assert "was not found" in response.text


def test_label_filter(db_path, client):
    add_row(db_path, id="a", name="web", labels=json.dumps({"tier": "front"}))
    add_row(db_path, id="b", name="db", labels=json.dumps({"tier": "back"}))
    add_row(db_path, id="c", name="tool", labels=json.dumps({}))

    by_value = client.get("/", params={"label": "tier=back"}).text
    assert ">db<" in by_value and ">web<" not in by_value
    assert "1 match" in by_value and "1 matches" not in by_value

    by_key = client.get("/", params={"label": "tier"}).text
    assert ">db<" in by_key and ">web<" in by_key and ">tool<" not in by_key

    none = client.get("/", params={"label": "missing"}).text
    assert "No containers match the current filters" in none


def test_networks_pages(db_path, client):
    add_row(db_path, id="a", name="web", networks=json.dumps(["front", "back"]))
    add_row(db_path, id="b", name="db", networks=json.dumps(["back"]), status="exited")

    index = client.get("/networks").text
    assert 'href="/networks/back"' in index and 'href="/networks/front"' in index

    back = client.get("/networks/back").text
    assert ">web<" in back and ">db<" in back
    front = client.get("/networks/front").text
    assert ">web<" in front and ">db<" not in front

    assert client.get("/networks/nope").status_code == 404


def test_labels_page_links_to_filter(db_path, client):
    add_row(db_path, labels=json.dumps({"tier": "front end"}))
    html = client.get("/labels").text
    assert 'href="/?label=tier"' in html
    assert 'href="/?label=tier%3Dfront%20end"' in html  # URL-encoded key=value


def test_label_values_are_escaped(db_path, client):
    add_row(db_path, labels=json.dumps({"note": "<b>bold</b>"}))
    html = client.get("/containers/abc").text
    assert "<b>bold</b>" not in html
    assert "&lt;b&gt;bold&lt;/b&gt;" in html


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


def test_logo_and_favicons_are_served(client):
    for path, content_type in [
        ("/static/img/logo.svg", "image/svg+xml"),
        ("/static/img/favicon.ico", "image/"),
        ("/static/img/apple-touch-icon.png", "image/png"),
        ("/favicon.ico", "image/x-icon"),
    ]:
        response = client.get(path)
        assert response.status_code == 200, path
        assert content_type in response.headers["content-type"], path


def test_pages_link_logo_and_favicon(client):
    html = client.get("/").text
    # url_for() renders absolute URLs, so only the path ending is checked
    assert '/static/img/logo.svg" type="image/svg+xml"' in html
    assert '/static/img/apple-touch-icon.png"' in html
    assert 'class="logo"' in html


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ports_and_health_in_table(db_path, client):
    add_row(db_path)
    html = client.get("/").text
    assert 'href="http://127.0.0.1:8080"' in html  # link uses the dashboard host
    assert html.count("8080 → 80/tcp") == 1  # IPv4/IPv6 duplicate collapsed
    assert "health-healthy" in html


def test_healthy_containers_have_no_attention_block(db_path, client):
    add_row(db_path)
    assert "Needs attention" not in client.get("/").text


def test_attention_block_lists_problems(db_path, client):
    add_row(db_path, id="ok", name="fine")
    add_row(db_path, id="u", name="sick", health="unhealthy")
    add_row(db_path, id="e", name="crashed", status="exited", exit_code=1, health=None)
    add_row(db_path, id="s", name="stopped", status="exited", exit_code=143, health=None)

    html = client.get("/").text

    assert "Needs attention" in html
    assert "healthcheck failing" in html
    assert "exited with code 1" in html
    assert "crashed" in html and "sick" in html
    # Normal docker stop (143) is not a problem
    attention = html.split('class="attention"')[1].split("</section>")[0]
    assert "stopped" not in attention and "fine" not in attention


def test_detail_shows_io_and_pids(db_path, client):
    add_row(
        db_path,
        net_rx_bytes=3 * 1024 * 1024,
        net_tx_bytes=2048,
        block_read_bytes=1024,
        block_write_bytes=0,
        pids=12,
        pids_limit=100,
    )
    html = client.get("/containers/abc").text
    resources = html.split("<h3>Resources</h3>")[1].split("</section>")[0]
    assert "↓ 3.0 MiB" in resources and "↑ 2.0 KiB" in resources
    assert "read 1.0 KiB / write 0 B" in resources
    assert "12" in resources and "of 100 allowed" in resources


def test_detail_io_unknown_shows_dash(db_path, client):
    add_row(db_path, status="exited")
    resources = client.get("/containers/abc").text.split("<h3>Resources</h3>")[1].split("</section>")[0]
    for label in ("Network", "Block I/O", "Processes (PIDs)"):
        assert f"<dt>{label}</dt>" in resources
        value = resources.split(f"<dt>{label}</dt>")[1].split("</dd>")[0]
        assert value.replace("<dd>", "").strip() == "—", label


def test_detail_shows_state(db_path, client):
    add_row(db_path, status="exited", exit_code=137, oom_killed=1, restart_count=5, health=None)
    html = client.get("/containers/abc").text
    assert "exited (137)" in html
    assert "out of memory" in html
    assert "killed by OOM" in html
    assert "restarted 5 times" in html


def health_log(*results):
    """Stored healthcheck results, newest first: (exit_code, output) pairs."""
    return json.dumps(
        [
            {"start": iso(30 * n), "end": iso(30 * n), "exit_code": code, "output": out, "truncated": False}
            for n, (code, out) in enumerate(results)
        ]
    )


def test_attention_shows_last_healthcheck_output(db_path, client):
    add_row(
        db_path,
        health="unhealthy",
        health_failing_streak=3,
        health_log=health_log((1, "curl: (7) Failed to connect to localhost port 80\nmore"), (0, "OK")),
    )

    attention = client.get("/").text.split('class="attention"')[1].split("</section>")[0]

    assert "healthcheck failing (3 times in a row)" in attention
    assert "curl: (7) Failed to connect to localhost port 80 …" in attention
    assert "more" not in attention  # only the first line


def test_detail_shows_healthcheck_results(db_path, client):
    add_row(
        db_path,
        health="unhealthy",
        health_failing_streak=1,
        health_log=health_log((1, "<b>HTTP 500</b>"), (0, "")),
    )

    html = client.get("/containers/abc").text
    section = html.split("<h3>Healthcheck</h3>")[1].split("</section>")[0]

    assert "failed" in section and "exit code 1" in section
    assert "&lt;b&gt;HTTP 500&lt;/b&gt;" in section  # output is escaped
    assert "passed" in section and "(no output)" in section
    assert "Failed 1 time in a row" in section


def test_no_healthcheck_section_without_healthcheck(db_path, client):
    add_row(db_path, health=None)
    assert "<h3>Healthcheck</h3>" not in client.get("/containers/abc").text


def names_in_order(html):
    """Container names as they appear in the table."""
    return re.findall(r'class="name" href="/containers/[^"]+">([^<]+)<', html.split("<table>")[1])


def three_containers(db_path):
    add_row(
        db_path,
        id="a",
        name="api",
        image="shop/api:1.0",
        cpu_percent=50.0,
        labels=json.dumps({"env": "prod"}),
        networks=json.dumps(["back"]),
    )
    add_row(
        db_path,
        id="b",
        name="db",
        image="postgres:16",
        cpu_percent=5.0,
        labels=json.dumps({"env": "prod"}),
        networks=json.dumps(["back"]),
    )
    add_row(
        db_path,
        id="c",
        name="worker",
        image="shop/worker:1.0",
        status="exited",
        exit_code=1,
        cpu_percent=None,
        labels=json.dumps({"env": "dev"}),
        networks=json.dumps(["front"]),
    )


def test_search_by_name_image_label_network(db_path, client):
    three_containers(db_path)
    assert names_in_order(client.get("/", params={"q": "postgres"}).text) == ["db"]
    assert names_in_order(client.get("/", params={"q": ":1.0"}).text) == ["api", "worker"]
    assert names_in_order(client.get("/", params={"q": "env=dev"}).text) == ["worker"]
    assert names_in_order(client.get("/", params={"q": "front"}).text) == ["worker"]
    # several words: all must match
    assert names_in_order(client.get("/", params={"q": ":1.0 prod"}).text) == ["api"]


def test_quick_state_filters_and_counts(db_path, client):
    three_containers(db_path)
    html = client.get("/", params={"state": "stopped"}).text
    assert names_in_order(html) == ["worker"]
    assert 'Running <span class="muted">2</span>' in html
    assert names_in_order(client.get("/", params={"state": "problems"}).text) == ["worker"]
    # unknown value falls back to "all"
    assert len(names_in_order(client.get("/", params={"state": "bogus"}).text)) == 3


def test_network_filter_param(db_path, client):
    three_containers(db_path)
    assert names_in_order(client.get("/", params={"network": "back"}).text) == ["api", "db"]


def test_sorting(db_path, client):
    three_containers(db_path)
    # CPU defaults to descending; stopped container (no CPU) goes last
    assert names_in_order(client.get("/", params={"sort": "cpu"}).text) == ["api", "db", "worker"]
    assert names_in_order(client.get("/", params={"sort": "cpu", "order": "asc"}).text) == [
        "db",
        "api",
        "worker",
    ]
    assert names_in_order(client.get("/", params={"sort": "name", "order": "desc"}).text) == [
        "worker",
        "db",
        "api",
    ]


def test_sort_links_keep_other_filters(db_path, client):
    three_containers(db_path)
    html = client.get("/", params={"q": "shop", "state": "running"}).text
    assert 'href="/?q=shop&amp;state=running&amp;sort=cpu"' in html


def test_networks_search(db_path, client):
    add_row(db_path, id="a", name="web", networks=json.dumps(["front", "back"]))
    add_row(db_path, id="b", name="db", networks=json.dumps(["back"]))

    by_network = client.get("/networks", params={"q": "FRONT"}).text
    assert 'href="/networks/front"' in by_network
    assert 'href="/networks/back"' not in by_network

    # Container names attached to a network are searchable too
    by_container = client.get("/networks", params={"q": "db"}).text
    assert 'href="/networks/back"' in by_container
    assert 'href="/networks/front"' not in by_container

    assert "No networks match" in client.get("/networks", params={"q": "zzz"}).text


def test_labels_search(db_path, client):
    add_row(db_path, id="a", name="web", labels=json.dumps({"env": "prod", "tier": "front"}))
    add_row(db_path, id="b", name="db", labels=json.dumps({"env": "dev"}))

    html = client.get("/labels", params={"q": "env=prod"}).text
    assert "/?label=env%3Dprod" in html
    assert "/?label=env%3Ddev" not in html  # non-matching values are hidden
    assert "/?label=tier" not in html

    by_key = client.get("/labels", params={"q": "tier"}).text
    assert "/?label=tier" in by_key and "/?label=env" not in by_key

    assert "No labels match" in client.get("/labels", params={"q": "zzz"}).text


def test_metrics_link_in_header(db_path, client):
    add_row(db_path)
    assert 'href="/metrics"' in client.get("/").text


def test_search_clear_link(db_path, client):
    add_row(db_path)
    assert "search-clear" not in client.get("/").text
    html = client.get("/", params={"q": "web", "state": "running"}).text
    assert 'class="search-clear" href="/?state=running"' in html  # other filters are kept
    assert 'class="search-clear" href="/networks"' in client.get("/networks", params={"q": "x"}).text
    assert 'class="search-clear" href="/labels"' in client.get("/labels", params={"q": "x"}).text
