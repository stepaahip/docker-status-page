"""
Small line charts as SVG, drawn on the server: no JavaScript, no chart library.

draw_chart() computes the geometry (scale, line paths, hover areas); the `chart` macro in
templates/_charts.html turns it into SVG. Colours and line widths are in style.css.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Tuple

# An unbroken piece of a line: (time in ms, value), oldest first
Segment = List[Tuple[int, float]]

# Size of the drawing in SVG units; the page scales it to the width of the column
WIDTH, HEIGHT = 480, 140
LEFT, RIGHT, TOP, BOTTOM = 58, 472, 10, 118
# More points than this cannot be told apart at this size: neighbours are averaged
MAX_POINTS = 240


@dataclass(frozen=True)
class Series:
    """One line. The name is shown in the legend (empty for a chart with a single line)."""

    name: str
    segments: List[Segment]


@dataclass(frozen=True)
class Line:
    """A drawn series with the numbers for the legend."""

    name: str
    path: str  # SVG path
    area: str  # the same line closed down to 0; "" = not filled
    dots: List[Tuple[float, float]]  # points without neighbours: a line needs two
    now: str
    maximum: str


@dataclass(frozen=True)
class Slot:
    """Hover area around one moment: the browser shows the text as a tooltip."""

    x: float
    width: float
    cursor: float
    text: str


@dataclass(frozen=True)
class Chart:
    title: str
    note: str
    lines: List[Line]
    y_ticks: List[Tuple[float, str]]
    x_ticks: List[Tuple[float, str, str]]  # x, label, text-anchor
    slots: List[Slot]
    averaged: bool  # drawn from averaged points, see MAX_POINTS


def nice_step(largest: float, binary: bool) -> float:
    """
    Distance between grid lines: a round number that covers `largest` in at most 3 steps.
    Bytes use round numbers of KiB, MiB, ... (binary), percent 1 / 2 / 5 / 10 / ...
    """
    rough = largest / 3
    if binary:
        unit = 1024.0 ** max(0, math.floor(math.log(rough, 1024)))
        factors = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1024]
    else:
        unit = 10.0 ** math.floor(math.log10(rough))
        factors = [1, 2, 5, 10]
    return next((f * unit for f in factors if f * unit >= rough), factors[-1] * unit)


def tick_labels(step: float, steps: int, binary: bool) -> List[str]:
    """0%, 10%, 20% or 0 KiB, 500 KiB, 1000 KiB: all in the unit of the step, so all are round."""
    if not binary:
        return [f"{round(i * step, 6):g}%" for i in range(steps + 1)]
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    power = min(int(math.log(step, 1024)), len(units) - 1)
    return [f"{i * step / 1024**power:g} {units[power]}" for i in range(steps + 1)]


def average_neighbours(segment: Segment, bucket_ms: float) -> Segment:
    """One averaged point per time bucket."""
    buckets: Dict[int, Segment] = {}
    for t, v in segment:
        buckets.setdefault(int(t // bucket_ms), []).append((t, v))
    return [
        (round(sum(t for t, _ in group) / len(group)), sum(v for _, v in group) / len(group))
        for group in buckets.values()
    ]


def _ago(ms: int) -> str:
    seconds = ms // 1000
    if seconds < 60:
        return f"{seconds} s ago"
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    return f"{seconds // 3600} h {seconds % 3600 // 60} min ago"


def _slots(
    series: List[Series],
    fmt: Callable[[Optional[float]], str],
    now_ms: int,
    max_gap: float,
    x_of: Callable[[float], float],
) -> List[Slot]:
    """One hover area per moment, reaching half-way to its neighbours (not across a gap)."""
    values: Dict[int, List[Optional[float]]] = {}
    for index, s in enumerate(series):
        for segment in s.segments:
            for t, v in segment:
                values.setdefault(t, [None] * len(series))[index] = v
    times = sorted(values)
    slots = []
    for i, t in enumerate(times):
        start = max((times[i - 1] + t) / 2, t - max_gap / 2) if i else t - max_gap / 2
        end = min((t + times[i + 1]) / 2, t + max_gap / 2) if i + 1 < len(times) else t + max_gap / 2
        clock = datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%H:%M:%S")
        shown = ", ".join(f"{s.name} {fmt(v)}".strip() for s, v in zip(series, values[t], strict=True))
        x, right = x_of(start), x_of(end)
        text = f"{shown} · {_ago(now_ms - t)} ({clock} UTC)"
        slots.append(Slot(x, round(right - x, 1), x_of(t), text))
    return slots


def draw_chart(
    title: str,
    series: List[Series],
    fmt: Callable[[Optional[float]], str],
    since_ms: int,
    now_ms: int,
    max_gap: float,
    x_labels: Tuple[str, str, str],
    *,
    smallest_top: float = 1000.0,
    binary: bool = True,
    note: str = "",
) -> Chart:
    """
    Lay out one chart from 0 to the largest value of the period. `smallest_top` keeps noise
    around 0 from filling the whole height; `binary` = the values are bytes, not percent.
    """
    all_values = [v for s in series for segment in s.segments for _, v in segment]
    top = max([smallest_top, *all_values])
    step = nice_step(top, binary)
    steps = math.ceil(top / step)

    def x_of(t: float) -> float:
        share = (t - since_ms) / (now_ms - since_ms)
        return round(LEFT + min(max(share, 0), 1) * (RIGHT - LEFT), 1)

    def y_of(v: float) -> float:
        return round(BOTTOM - v / (step * steps) * (BOTTOM - TOP), 1)

    def draw_line(original: Series, thinned: Series) -> Line:
        path, area, dots = [], [], []
        for segment in thinned.segments:
            xy = [(x_of(t), y_of(v)) for t, v in segment]
            if len(xy) == 1:
                dots.append(xy[0])
                continue
            piece = "M" + " L".join(f"{x} {y}" for x, y in xy)
            path.append(piece)
            area.append(f"{piece} L{xy[-1][0]} {BOTTOM} L{xy[0][0]} {BOTTOM} Z")
        # Numbers from the original points: averaging would hide a short peak
        last = original.segments[-1][-1] if original.segments else None
        is_current = last is not None and now_ms - last[0] <= max_gap
        return Line(
            name=original.name,
            path=" ".join(path),
            area=" ".join(area) if len(series) == 1 else "",  # two washes would mix colours
            dots=dots,
            now=fmt(last[1] if last is not None and is_current else None),
            maximum=fmt(max((v for seg in original.segments for _, v in seg), default=None)),
        )

    thinned = series
    averaged = max(sum(len(segment) for segment in s.segments) for s in series) > MAX_POINTS
    if averaged:
        bucket_ms = (now_ms - since_ms) / MAX_POINTS
        thinned = [Series(s.name, [average_neighbours(seg, bucket_ms) for seg in s.segments]) for s in series]

    middle = (LEFT + RIGHT) / 2
    return Chart(
        title=title,
        note=note,
        lines=[draw_line(o, t) for o, t in zip(series, thinned, strict=True)],
        y_ticks=[(y_of(i * step), label) for i, label in enumerate(tick_labels(step, steps, binary))],
        x_ticks=[(LEFT, x_labels[0], "start"), (middle, x_labels[1], "middle"), (RIGHT, x_labels[2], "end")],
        slots=_slots(thinned, fmt, now_ms, max_gap, x_of),
        averaged=averaged,
    )
