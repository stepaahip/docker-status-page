"""Metrics history: points from the database -> lines, periods, the block on the page."""

import json
import re
import sqlite3
import time
from contextlib import closing

import pytest

from app import history
from app.charts import MAX_POINTS
from tests.conftest import create_db, drop_table

NOW = 1_796_126_400_000  # 2026-12-01 12:00 UTC, passed in explicitly
STEP = 30_000  # one collector pass
START, RESTART = "2026-12-01T08:00:00Z", "2026-12-01T11:58:45.5Z"
CONTAINER = "a" * 64


def point(steps_ago, now=NOW, **overrides):
    base = {
        "time_ms": now - steps_ago * STEP,
        "running": 1,
        "started_at": START,
        "cpu_percent": 5.0,
        "mem_usage_bytes": 1000,
        "net_rx_bytes": 0,
        "net_tx_bytes": 0,
        "block_read_bytes": 0,
        "block_write_bytes": 0,
        "pids": 1,
    }
    return {**base, **overrides}


def stopped(steps_ago):
    empty = dict.fromkeys(("cpu_percent", "mem_usage_bytes", "net_rx_bytes", "pids"))
    return point(steps_ago, running=0, **empty)


def segments(points, value_of):
    """Lines as (passes ago, value), easier to read than timestamps."""
    found = history.build_segments(points, value_of, max_gap=2.5 * STEP)
    return [[((NOW - t) / STEP, v) for t, v in segment] for segment in found]


CPU, RECEIVED = history.value("cpu_percent"), history.rate("net_rx_bytes")


# --- Zero, gap, restart ---------------------------------------------------------------


def test_running_container_is_one_line():
    assert segments([point(2, cpu_percent=1.0), point(1, cpu_percent=2.0)], CPU) == [[(2, 1.0), (1, 2.0)]]


def test_stopped_container_is_zero_not_a_gap():
    points = [point(3), stopped(2), stopped(1), point(0, started_at=RESTART)]
    assert segments(points, CPU) == [[(3, 5.0), (2, 0.0), (1, 0.0), (0, 5.0)]]
    assert segments(points, RECEIVED) == [[(2, 0.0), (1, 0.0), (0, 0.0)]]


def test_restart_between_two_passes_drops_to_zero():
    # Restarted 74.5 s before NOW = 2.4833 passes ago
    points = [point(3), point(2, started_at=RESTART)]
    [[before, restart, after]] = segments(points, CPU)
    assert (before, after) == ((3, 5.0), (2, 5.0))
    assert restart == (pytest.approx(74.5 / 30), 0.0)


def test_restart_moment_stays_between_the_points():
    # The pass time is taken first: the container may have started a moment "after" it
    points = [point(3), point(2, started_at="2026-12-01T11:59:01Z")]
    assert segments(points, CPU) == [[(3, 5.0), (2, 0.0), (2, 5.0)]]


def test_rate_after_a_restart_is_zero_even_if_the_new_total_is_bigger():
    points = [
        point(3, net_rx_bytes=0),
        point(2, net_rx_bytes=30_000),
        point(1, net_rx_bytes=90_000, started_at=RESTART),
        point(0, net_rx_bytes=120_000, started_at=RESTART),
    ]
    [line] = segments(points, RECEIVED)
    assert [v for _, v in line] == [1000.0, 0.0, 0.0, 1000.0]  # the second one is the restart itself


def test_missing_stats_are_a_gap():
    points = [point(3), point(2, cpu_percent=None), point(1)]
    assert segments(points, CPU) == [[(3, 5.0)], [(1, 5.0)]]


def test_collector_downtime_is_a_gap():
    points = [point(12), point(11), point(1, net_rx_bytes=5000), point(0, net_rx_bytes=5000)]
    assert segments(points, CPU) == [[(12, 5.0), (11, 5.0)], [(1, 5.0), (0, 5.0)]]
    # No rate over the downtime: nobody knows when the bytes came
    assert segments(points, RECEIVED) == [[(11, 0.0)], [(0, 0.0)]]


def test_smaller_total_without_a_restart_is_unknown():
    points = [point(2, net_rx_bytes=500), point(1, net_rx_bytes=100), point(0, net_rx_bytes=100)]
    assert segments(points, RECEIVED) == [[(0, 0.0)]]


def test_gap_limit_follows_the_real_distance():
    assert history.gap_limit([point(1), point(0)], interval_seconds=10) == 2.5 * STEP  # slow passes
    assert history.gap_limit([point(1), point(0)], interval_seconds=300) == 2.5 * 300_000  # just raised
    assert history.gap_limit([point(0)], interval_seconds=30) == 2.5 * STEP


# --- Periods --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("retention", "periods"),
    [(60, [5, 15, 60]), (1440, [5, 15, 60, 1440]), (30, [5, 15, 30]), (15, [5, 15]), (3, [3])],
)
def test_available_periods(retention, periods):
    assert history.available_periods(retention) == periods


@pytest.mark.parametrize(
    ("raw", "periods", "chosen"),
    [
        ("15", [5, 15, 60], 15),
        (None, [5, 15, 60, 1440], 60),
        (None, [5, 15, 30], 30),
        ("1440", [5, 15, 60], 60),  # no longer kept
        ("abc", [5, 15, 60], 60),
        ("-5", [5, 15, 60], 60),
    ],
)
def test_choose_period(raw, periods, chosen):
    assert history.choose_period(raw, periods) == chosen


def test_period_titles():
    assert [history.period_title(m) for m in (2.5, 60, 90, 120, 1440)] == [
        "2.5 min",
        "60 min",
        "90 min",
        "2 h",
        "24 h",
    ]


# --- Charts ---------------------------------------------------------------------------


def test_charts_show_current_value_and_peak():
    points = [
        point(3, net_rx_bytes=0),
        point(2, cpu_percent=40.0, net_rx_bytes=30 * 2048),
        point(1, net_rx_bytes=30 * 2048),
    ]
    cpu, memory, network, block = history.build_charts(points, NOW, 5, mem_limit_bytes=1024**3)
    assert [c.title for c in (cpu, memory, network, block)] == ["CPU", "Memory", "Network", "Block I/O"]
    assert (cpu.lines[0].now, cpu.lines[0].maximum) == ("5.0%", "40.0%")
    assert memory.note == "limit 1.0 GiB"
    assert [(line.name, line.now, line.maximum) for line in network.lines] == [
        ("↓ received", "0 B/s", "2.0 KiB/s"),
        ("↑ sent", "0 B/s", "0 B/s"),
    ]
    assert cpu.slots[-1].text == "5.0% · 30 s ago (11:59:30 UTC)"
    assert network.slots[0].text == "↓ received 2.0 KiB/s, ↑ sent 0 B/s · 1 min ago (11:59:00 UTC)"


def test_only_the_period_is_drawn_but_the_point_before_it_gives_the_first_rate():
    points = [point(n, net_rx_bytes=(12 - n) * 30_000) for n in (11, 10, 9)]
    network = history.build_charts(points, NOW, 5)[2]
    assert len(network.slots) == 2


def test_old_data_has_no_current_value():
    assert history.build_charts([point(5), point(4)], NOW, 5)[0].lines[0].now == "—"


def test_no_charts_without_points_in_the_period():
    assert history.build_charts([], NOW, 5) == []
    assert history.build_charts([point(20)], NOW, 5) == []
    assert history.build_charts([point(-3)], NOW, 5) == []  # from the "future": the clock was set back


def test_charts_without_any_stats():
    empty = dict.fromkeys(("cpu_percent", "mem_usage_bytes", "net_rx_bytes", "net_tx_bytes"))
    cpu = history.build_charts([point(1, **empty)], NOW, 5)[0]
    assert (cpu.lines[0].path, cpu.lines[0].now, cpu.lines[0].maximum, cpu.slots) == ("", "—", "—", [])


def test_long_period_is_thinned_but_keeps_the_real_peak_and_gaps():
    points = [point(n) for n in range(2880, 0, -1) if not 1000 < n < 1500]
    points[100]["cpu_percent"] = 100.0
    cpu = history.build_charts(points, NOW, 1440)[0]
    assert len(cpu.slots) <= MAX_POINTS + 2
    assert cpu.lines[0].maximum == "100.0%"
    assert cpu.lines[0].path.count("M") == 2
    assert cpu.averaged and not history.build_charts(points[-20:], NOW, 60)[0].averaged


# --- Page -----------------------------------------------------------------------------


@pytest.fixture
def page(db_path, client):
    """page(points, minutes=60, period=None): the container page with this history."""

    def get(points, minutes="60", period=None, status="running"):
        create_db(db_path)
        fields = {
            "COLLECTOR_HISTORY_MINUTES": {"value": minutes},
            "COLLECTOR_INTERVAL_SECONDS": {"value": "30"},
        }
        with closing(sqlite3.connect(db_path)) as conn, conn:
            conn.execute(
                "INSERT INTO containers (id, name, status, labels, networks, is_compose, last_seen_at) "
                "VALUES (?, 'web', ?, '{}', '[]', 0, '2026-12-01T12:00:00+00:00')",
                (CONTAINER, status),
            )
            conn.execute(
                "INSERT INTO app_status VALUES ('settings', ?, '2026-12-01T12:00:00+00:00')",
                (json.dumps({"fields": fields}),),
            )
            for p in points:
                row = {"container_id": CONTAINER, **p}
                marks = ", ".join(f":{key}" for key in row)
                conn.execute(f"INSERT INTO metrics_history ({', '.join(row)}) VALUES ({marks})", row)
        response = client.get(f"/containers/{CONTAINER}", params={"period": period} if period else {})
        assert response.status_code == 200
        return response.text

    return get


@pytest.fixture
def recent():
    """Points that are recent for the real clock: the page uses it."""
    now = int(time.time() * 1000)
    return [point(n, now=now) for n in (3, 2, 1)]


def test_page_shows_the_charts(page, recent):
    html = page(recent, period="15")
    assert html.count("<svg viewBox") == 4
    assert re.search(r'class="chip active" href="[^"]*period=15#history">15 min<', html)
    assert "−7.5 min" in html
    # The Content-Security-Policy blocks inline styles
    assert "style=" not in html


def test_page_without_points(page):
    html = page([])
    assert "No data in this period yet" in html and "<svg viewBox" not in html


def test_page_with_history_turned_off(page, recent):
    html = page(recent, minutes="0")
    assert "Turned off" in html and "<svg viewBox" not in html


def test_page_with_an_older_collector(page, db_path):
    create_db(db_path)
    drop_table(db_path, "metrics_history")
    assert 'id="history"' not in page([])
