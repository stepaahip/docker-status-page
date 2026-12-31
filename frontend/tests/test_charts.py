"""Geometry of the SVG charts."""

import pytest

from app.charts import (
    BOTTOM,
    LEFT,
    MAX_POINTS,
    RIGHT,
    TOP,
    Series,
    average_neighbours,
    draw_chart,
    nice_step,
    tick_labels,
)
from app.templating import format_percent

LABELS = ("−1 min", "−30 s", "now")


def draw(*segments, **options):
    options = {"smallest_top": 1.0, "binary": False, **options}
    series = [Series("", list(segments))]
    return draw_chart("CPU", series, format_percent, 0, 60_000, 25_000, LABELS, **options)


@pytest.mark.parametrize(
    ("largest", "binary", "step"),
    [
        (1, False, 0.5),
        (3, False, 1),
        (100, False, 50),
        (850, False, 500),
        (1024, True, 500),
        (3000, True, 1024),
        (900 * 1024**2, True, 500 * 1024**2),
        (3000 * 1024**2, True, 1024**3),
        (1, True, 1),
    ],
)
def test_nice_step(largest, binary, step):
    assert nice_step(largest, binary) == step


@pytest.mark.parametrize(
    ("step", "steps", "binary", "labels"),
    [
        (0.2, 3, False, ["0%", "0.2%", "0.4%", "0.6%"]),
        (500, 3, True, ["0 B", "500 B", "1000 B", "1500 B"]),  # not 1.46484 KiB
        (1024, 2, True, ["0 KiB", "1 KiB", "2 KiB"]),
        (500 * 1024**2, 2, True, ["0 MiB", "500 MiB", "1000 MiB"]),
        (1024**3, 1, True, ["0 GiB", "1 GiB"]),
        (1024**4, 1, True, ["0 TiB", "1 TiB"]),
    ],
)
def test_tick_labels(step, steps, binary, labels):
    assert tick_labels(step, steps, binary) == labels


def test_line_fits_into_the_plot():
    chart = draw([(0, 0.0), (30_000, 50.0), (60_000, 100.0)])
    middle = (LEFT + RIGHT) / 2
    assert chart.lines[0].path == f"M{LEFT}.0 {BOTTOM}.0 L{middle} {(TOP + BOTTOM) / 2} L{RIGHT}.0 {TOP}.0"
    assert chart.lines[0].area.endswith("Z")
    assert [label for _, label in chart.y_ticks] == ["0%", "50%", "100%"]


def test_noise_around_zero_stays_low():
    chart = draw([(0, 0.01), (60_000, 0.02)])
    assert [label for _, label in chart.y_ticks] == ["0%", "0.5%", "1%"]


def test_lonely_point_is_a_dot():
    line = draw([(0, 1.0), (10_000, 1.0)], [(50_000, 1.0)]).lines[0]
    assert line.path.count("M") == 1 and len(line.dots) == 1


def test_hover_areas_do_not_reach_across_a_gap():
    slots = draw([(0, 1.0), (10_000, 1.0)], [(50_000, 1.0)]).slots
    assert len(slots) == 3
    assert slots[1].x + slots[1].width < slots[2].x
    assert slots[0].x == LEFT and slots[2].x + slots[2].width <= RIGHT + 0.1


def test_average_neighbours():
    assert average_neighbours([(0, 1.0), (10, 3.0), (100, 5.0)], 50) == [(5, 2.0), (100, 5.0)]


def test_many_points_are_thinned():
    chart = draw([(t, 1.0) for t in range(0, 60_000, 50)])
    assert len(chart.slots) == MAX_POINTS
