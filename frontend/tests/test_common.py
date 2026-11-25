"""Unit tests for filtering and grouping helpers."""

from app.routes.common import (
    filter_by_label,
    group_labels,
    group_networks,
    matches_query,
    parse_label_filter,
    search_labels,
    sort_containers,
)


def c(name, labels=None, networks=None, status="running"):
    return {"name": name, "labels": labels or {}, "networks": networks or [], "status": status}


def test_parse_label_filter():
    assert parse_label_filter(None) is None
    assert parse_label_filter("  ") is None
    assert parse_label_filter("tier") == ("tier", None)
    assert parse_label_filter("tier=back") == ("tier", "back")
    assert parse_label_filter("tier=") == ("tier", "")  # explicit empty value
    assert parse_label_filter("url=a=b") == ("url", "a=b")  # split on the first "=" only


def test_filter_by_label():
    items = [c("a", {"tier": "front"}), c("b", {"tier": "back"}), c("x")]
    assert [i["name"] for i in filter_by_label(items, ("tier", None))] == ["a", "b"]
    assert [i["name"] for i in filter_by_label(items, ("tier", "back"))] == ["b"]


def test_group_networks():
    items = [c("a", networks=["back", "front"]), c("b", networks=["back"], status="exited")]
    assert group_networks(items) == [
        {"name": "back", "total": 2, "running": 1, "containers": ["a", "b"]},
        {"name": "front", "total": 1, "running": 1, "containers": ["a"]},
    ]


def test_search_labels_recounts_matching_values():
    labels = group_labels([c("a", {"env": "prod"}), c("b", {"env": "prod"}), c("d", {"env": "dev"})])
    assert search_labels(labels, "PROD") == [{"key": "env", "total": 2, "values": [("prod", 2)]}]
    assert search_labels(labels, "env") == labels
    assert search_labels(labels, "nothing") == []


def test_group_labels():
    items = [c("a", {"tier": "front", "team": "x"}), c("b", {"tier": "front"}), c("d", {"tier": "back"})]
    assert group_labels(items) == [
        {"key": "team", "total": 1, "values": [("x", 1)]},
        {"key": "tier", "total": 3, "values": [("back", 1), ("front", 2)]},
    ]


def full(name, **kw):
    base = {
        "name": name,
        "id": name + "id",
        "image": "img",
        "status": "running",
        "health": None,
        "compose_project": None,
        "compose_service": None,
        "networks": [],
        "labels": {},
        "ports": [],
        "mounts": [],
        "cpu_percent": None,
    }
    base.update(kw)
    return base


def test_matches_query_fields():
    c1 = full(
        "web",
        image="nginx:1.27",
        labels={"team": "Payments"},
        ports=[{"host_port": 8080, "container_port": 80, "protocol": "tcp"}],
        mounts=[{"name": "web_data", "source": None, "destination": "/data"}],
    )
    assert matches_query(c1, "NGINX")  # case-insensitive
    assert matches_query(c1, "payments")  # label value
    assert matches_query(c1, "team=payments")  # key=value
    assert matches_query(c1, "8080")  # host port
    assert matches_query(c1, "80/tcp")
    assert matches_query(c1, "web_data")  # volume name
    assert matches_query(c1, "web nginx")  # all words
    assert not matches_query(c1, "web postgres")


def test_sort_puts_unknown_last_in_both_directions():
    items = [full("a", cpu_percent=None), full("b", cpu_percent=1.0), full("c", cpu_percent=9.0)]
    assert [i["name"] for i in sort_containers(items, "cpu", descending=True)] == ["c", "b", "a"]
    assert [i["name"] for i in sort_containers(items, "cpu", descending=False)] == ["b", "c", "a"]
