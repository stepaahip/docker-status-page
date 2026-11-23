"""Unit tests for filtering and grouping helpers."""

from app.routes.common import filter_by_label, group_labels, group_networks, parse_label_filter


def c(name, labels=None, networks=None, status="running"):
    return {"name": name, "labels": labels or {}, "networks": networks or [], "status": status}


def test_parse_label_filter():
    assert parse_label_filter(None) is None
    assert parse_label_filter("  ") is None
    assert parse_label_filter("tier") == ("tier", None)
    assert parse_label_filter("tier=back") == ("tier", "back")
    assert parse_label_filter("tier=") == ("tier", "")          # explicit empty value
    assert parse_label_filter("url=a=b") == ("url", "a=b")      # split on the first "=" only


def test_filter_by_label():
    items = [c("a", {"tier": "front"}), c("b", {"tier": "back"}), c("x")]
    assert [i["name"] for i in filter_by_label(items, ("tier", None))] == ["a", "b"]
    assert [i["name"] for i in filter_by_label(items, ("tier", "back"))] == ["b"]


def test_group_networks():
    items = [c("a", networks=["back", "front"]), c("b", networks=["back"], status="exited")]
    assert group_networks(items) == [
        {"name": "back", "total": 2, "running": 1},
        {"name": "front", "total": 1, "running": 1},
    ]


def test_group_labels():
    items = [c("a", {"tier": "front", "team": "x"}), c("b", {"tier": "front"}), c("d", {"tier": "back"})]
    assert group_labels(items) == [
        {"key": "team", "total": 1, "values": [("x", 1)]},
        {"key": "tier", "total": 3, "values": [("back", 1), ("front", 2)]},
    ]
