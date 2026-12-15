"""Events page, recent events on the container page, event metrics and descriptions."""

import sqlite3
import time
from contextlib import closing

import pytest

from app.events import describe_event, signal_name, since_nano
from tests.test_routes import add_row

# Same columns as the collector's `events` table
EVENTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, time_nano INTEGER NOT NULL, time TEXT NOT NULL,
    container_id TEXT NOT NULL, container_name TEXT, image TEXT, compose_project TEXT,
    action TEXT NOT NULL, exit_code INTEGER, signal TEXT, health TEXT,
    UNIQUE (time_nano, container_id, action)
)
"""
INSERT = """
INSERT INTO events (time_nano, time, container_id, container_name, image, compose_project,
                    action, exit_code, signal, health)
VALUES (:time_nano, :time, :container_id, :container_name, :image, :compose_project,
        :action, :exit_code, :signal, :health)
"""
NANO = 1_000_000_000


def add_event(db_path, action, age_seconds=60, container_id="abc", name="web", **fields):
    time_nano = int((time.time() - age_seconds) * NANO)
    row = {
        "time_nano": time_nano,
        "time": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time_nano / NANO)),
        "container_id": container_id,
        "container_name": name,
        "image": "nginx:1.27",
        "compose_project": "shop",
        "action": action,
        "exit_code": None,
        "signal": None,
        "health": None,
        **fields,
    }
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute(EVENTS_SCHEMA)
        conn.execute(INSERT, row)


def table_rows(html):
    return html.split("<tbody>")[1].split("</tbody>")[0].count("<tr>")


# --- Descriptions -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("event", "label", "detail", "tone"),
    [
        ({"action": "start"}, "started", "", "good"),
        ({"action": "die", "exit_code": 1}, "exited", "exit code 1 (application error)", "bad"),
        (
            {"action": "die", "exit_code": 143},
            "exited",
            "exit code 143 (terminated (SIGTERM): normal docker stop)",
            "neutral",
        ),
        ({"action": "kill", "signal": "15"}, "killed", "SIGTERM", "neutral"),
        ({"action": "kill", "signal": "9"}, "killed", "SIGKILL", "warn"),
        ({"action": "oom"}, "out of memory", "", "bad"),
        ({"action": "restart"}, "restarted", "", "warn"),
        ({"action": "health_status", "health": "unhealthy"}, "unhealthy", "", "bad"),
        ({"action": "health_status", "health": "healthy"}, "healthy", "", "good"),
        ({"action": "destroy"}, "removed", "", "neutral"),
    ],
)
def test_describe_event(event, label, detail, tone):
    assert describe_event(event) == {"label": label, "detail": detail, "tone": tone}


def test_signal_name():
    assert signal_name("9") == "SIGKILL"
    assert signal_name("42") == "signal 42"
    assert signal_name("SIGHUP") == "SIGHUP"
    assert signal_name(None) == "unknown signal"


def test_since_nano():
    assert since_nano("all") == 0
    assert since_nano("1h", now=10_000) == (10_000 - 3600) * NANO


# --- Events page -------------------------------------------------------------------------


def test_events_tab_in_navigation(db_path, client):
    add_row(db_path)
    assert '<a href="/events" ' in client.get("/").text


def test_events_page_without_events_table(db_path, client):
    add_row(db_path)
    html = client.get("/events").text
    assert "No events yet" in html


def test_events_page_lists_newest_first_with_links(db_path, client):
    add_row(db_path)  # container "abc" named web exists
    add_event(db_path, "start", age_seconds=300)
    add_event(db_path, "die", age_seconds=60, exit_code=137)
    add_event(db_path, "destroy", age_seconds=30, container_id="old1", name="<b>gone</b>")

    html = client.get("/events").text

    assert "3 events in the last 24 hours" in html
    body = html.split("<tbody>")[1]
    assert body.index("gone") < body.index("exit code 137") < body.index("started")
    assert '<a class="name" href="/containers/abc">web</a>' in body
    # Removed container: name without a link, escaped
    assert (
        '&lt;b&gt;gone&lt;/b&gt;</span> <span class="muted" title="Container no longer exists">(removed)'
        in body
    )
    assert 'class="status event-bad">exited' in body
    # The header still counts containers, not events
    assert "1 container" in html.split('<nav class="tabs">')[0]


def test_new_container_not_yet_collected_is_not_marked_removed(db_path, client):
    add_row(db_path)
    add_event(db_path, "create", container_id="new1", name="fresh")
    body = client.get("/events").text.split("<tbody>")[1]
    assert '<span class="name">fresh</span>' in body
    assert "(removed)" not in body


def test_events_page_filters(db_path, client):
    add_row(db_path)
    add_event(db_path, "start", age_seconds=2 * 3600)
    add_event(db_path, "die", age_seconds=60, exit_code=1)
    add_event(db_path, "start", age_seconds=30, container_id="d1", name="db")
    add_event(db_path, "start", age_seconds=3 * 86400, container_id="d1", name="db")

    assert table_rows(client.get("/events").text) == 3
    assert table_rows(client.get("/events?period=1h").text) == 2
    assert table_rows(client.get("/events?period=all").text) == 4
    assert table_rows(client.get("/events?action=start").text) == 2
    html = client.get("/events?container=db&period=all").text
    assert table_rows(html) == 2
    assert '<option value="db" selected>' in html
    # Unknown values fall back to the defaults
    assert table_rows(client.get("/events?period=forever&action=rm").text) == 3


def test_events_page_no_match(db_path, client):
    add_row(db_path)
    add_event(db_path, "start")
    assert "No events match." in client.get("/events?action=oom").text


# --- Container page and metrics -------------------------------------------------------------


def test_container_page_shows_recent_events(db_path, client):
    add_row(db_path)
    add_event(db_path, "kill", age_seconds=90, signal="15")
    add_event(db_path, "start", container_id="other", name="other")

    html = client.get("/containers/abc").text
    section = html.split("<h3>Recent events</h3>")[1].split("</section>")[0]

    assert "SIGTERM" in section
    assert "started" not in section  # another container's event
    assert 'href="/events?container=web&amp;period=all"' in section


def test_container_page_without_events(db_path, client):
    add_row(db_path)
    assert "No events stored for this container." in client.get("/containers/abc").text


def test_metrics_count_events_of_the_last_hour(db_path, client):
    add_row(db_path)
    add_event(db_path, "die", age_seconds=60, exit_code=1)
    add_event(db_path, "die", age_seconds=120, exit_code=1, container_id="x", name="x")
    add_event(db_path, "die", age_seconds=2 * 3600)  # older than an hour

    text = client.get("/metrics").text

    assert 'docker_status_container_events_last_hour{action="die"} 2' in text
    assert 'docker_status_container_events_last_hour{action="oom"} 0' in text


def test_metrics_without_events_table(db_path, client):
    add_row(db_path)
    assert 'container_events_last_hour{action="die"}' not in client.get("/metrics").text
