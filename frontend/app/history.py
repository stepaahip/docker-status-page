"""
Metrics history of one container: from stored points to the charts on its page.

The collector stores one point per pass (table `metrics_history`). Here the points
become lines:

- A stopped container is drawn as 0, and a restart as a drop to 0 at the moment the
  container started again.
- Unknown is not 0: when the collector was down or Docker returned no stats, the line has
  a gap.
- Network and block I/O are stored as totals since the container started; the chart shows
  the rate between two neighbouring points.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Any, Callable, Dict, List, Optional

from app.charts import Chart, Segment, Series, draw_chart
from app.db import fetch_app_status, fetch_history
from app.templating import format_bytes, format_percent, parse_time

# Periods offered on the page, in minutes; a longer retention is added as the last one
PERIODS = (5, 15, 60)
DEFAULT_PERIOD = 60
# Used until the collector has published its settings
DEFAULT_RETENTION_MINUTES = 60
DEFAULT_INTERVAL_SECONDS = 30
# Two points further apart than this many intervals: the collector was down in between
GAP_INTERVALS = 2.5

MIB = 1024 * 1024

Point = Dict[str, Any]
# (previous point, point) -> value, None = unknown. The previous point is None at the start
# and after a gap.
ValueOf = Callable[[Optional[Point], Point], Optional[float]]


@dataclass(frozen=True)
class History:
    """What the History block on the container page shows."""

    enabled: bool
    period: int  # minutes
    periods: Dict[int, str]  # minutes -> title
    charts: List[Chart]  # empty = no points in the period


def period_title(minutes: float) -> str:
    """60 -> '60 min', 1440 -> '24 h'."""
    if minutes > 60 and minutes % 60 == 0:
        return f"{minutes / 60:g} h"
    return f"{minutes:g} min"


def available_periods(retention: int) -> List[int]:
    """The periods that fit into the retention, and the whole retention."""
    return [p for p in PERIODS if p < retention] + [retention]


def choose_period(raw: Optional[str], periods: List[int]) -> int:
    """The period from the URL; anything unknown falls back to an hour (or less if less is kept)."""
    if raw in [str(p) for p in periods]:
        return int(raw or 0)
    return max((p for p in periods if p <= DEFAULT_PERIOD), default=periods[0])


def _collector_setting(status: Optional[Dict[str, Any]], key: str, default: int) -> int:
    """A numeric setting as the collector published it."""
    try:
        return int((status or {})["fields"][key]["value"])
    except KeyError, TypeError, ValueError:
        return default


def gap_limit(points: List[Point], interval_seconds: int) -> float:
    """
    Longest normal distance between two points, in ms. The real distance is the interval
    plus the duration of a pass, so the usual distance in the data counts too.
    """
    distances = [b["time_ms"] - a["time_ms"] for a, b in zip(points, points[1:], strict=False)]
    usual = median(distances) if distances else 0
    return GAP_INTERVALS * max(usual, interval_seconds * 1000)


def _restarted(previous: Point, point: Point) -> bool:
    """Did the container start between the two points? (Its totals then began again at 0.)"""
    return not previous["running"] or previous["started_at"] != point["started_at"]


def value(column: str) -> ValueOf:
    """The stored value itself (CPU, memory)."""
    return lambda previous, point: point[column]


def rate(column: str) -> ValueOf:
    """Growth of a total per second since the previous point."""

    def per_second(previous: Optional[Point], point: Point) -> Optional[float]:
        if previous is None or point[column] is None:
            return None
        if _restarted(previous, point):
            return 0.0
        if previous[column] is None or point[column] < previous[column]:
            return None  # e.g. a network was disconnected: its bytes left the total
        return (point[column] - previous[column]) * 1000 / (point["time_ms"] - previous["time_ms"])

    return per_second


def build_segments(points: List[Point], value_of: ValueOf, max_gap: float) -> List[Segment]:
    """Unbroken pieces of the line, each a list of (time in ms, value)."""
    segments: List[Segment] = []
    segment: Segment = []
    previous: Optional[Point] = None

    def finish_segment() -> None:
        nonlocal segment
        if segment:
            segments.append(segment)
        segment = []

    for point in points:
        if previous is not None and point["time_ms"] - previous["time_ms"] > max_gap:
            finish_segment()
            previous = None
        if previous is not None and previous["running"] and point["running"] and _restarted(previous, point):
            started = parse_time(point["started_at"])
            if started is not None and segment:
                # The pass time is taken before the container is read, so keep it between the points
                moment = int(started.timestamp() * 1000)
                segment.append((min(max(moment, previous["time_ms"]), point["time_ms"]), 0.0))
        current = value_of(previous, point) if point["running"] else 0.0
        if current is None:
            finish_segment()
        else:
            segment.append((point["time_ms"], current))
        previous = point
    finish_segment()
    return segments


def _format_rate(number: Optional[float]) -> str:
    return "—" if number is None else f"{format_bytes(int(number))}/s"


def _format_memory(number: Optional[float]) -> str:
    return format_bytes(None if number is None else int(number))


def build_charts(
    points: List[Point],
    now_ms: int,
    minutes: int,
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
    mem_limit_bytes: Optional[int] = None,
) -> List[Chart]:
    """The four charts for the last `minutes`; an empty list if there is nothing to draw."""
    points = [p for p in points if p["time_ms"] <= now_ms]  # the clock may have been set back
    since_ms = now_ms - minutes * 60_000
    if not points or points[-1]["time_ms"] < since_ms:
        return []
    max_gap = gap_limit(points, interval_seconds)

    def series(name: str, value_of: ValueOf) -> Series:
        # Points before the period are only needed for the rate of its first point
        segments = [
            [(t, v) for t, v in segment if t >= since_ms]
            for segment in build_segments(points, value_of, max_gap)
        ]
        return Series(name, [segment for segment in segments if segment])

    def chart(
        title: str, lines: List[Series], fmt: Callable[[Optional[float]], str], **options: Any
    ) -> Chart:
        half = f"−{period_title(minutes / 2)}"
        labels = (f"−{period_title(minutes)}", half, "now")
        return draw_chart(title, lines, fmt, since_ms, now_ms, max_gap, labels, **options)

    limit = f"limit {format_bytes(mem_limit_bytes)}" if mem_limit_bytes else ""
    return [
        chart("CPU", [series("", value("cpu_percent"))], format_percent, smallest_top=1.0, binary=False),
        chart("Memory", [series("", value("mem_usage_bytes"))], _format_memory, smallest_top=MIB, note=limit),
        chart(
            "Network",
            [series("↓ received", rate("net_rx_bytes")), series("↑ sent", rate("net_tx_bytes"))],
            _format_rate,
        ),
        chart(
            "Block I/O",
            [series("read", rate("block_read_bytes")), series("write", rate("block_write_bytes"))],
            _format_rate,
        ),
    ]


def load_history(
    db_path: Path, container: Dict[str, Any], raw_period: Optional[str], now_ms: int
) -> Optional[History]:
    """The History block for a container; None if the collector does not store a history yet."""
    status = fetch_app_status(db_path, "settings")
    retention = _collector_setting(status, "COLLECTOR_HISTORY_MINUTES", DEFAULT_RETENTION_MINUTES)
    interval = _collector_setting(status, "COLLECTOR_INTERVAL_SECONDS", DEFAULT_INTERVAL_SECONDS)
    if retention <= 0:
        return History(enabled=False, period=0, periods={}, charts=[])
    periods = available_periods(retention)
    minutes = choose_period(raw_period, periods)
    # A little more than the period: the first rate needs the point before it
    since_ms = now_ms - minutes * 60_000 - int(GAP_INTERVALS * interval * 1000)
    points = fetch_history(db_path, container["id"], since_ms)
    if points is None:
        return None
    charts = build_charts(points, now_ms, minutes, interval, container["mem_limit_bytes"])
    return History(True, minutes, {p: period_title(p) for p in periods}, charts)
