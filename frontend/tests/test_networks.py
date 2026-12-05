"""Tests for the networks list, detail and inspect pages and app/networks.py."""

import json
import sqlite3
from contextlib import closing

import pytest

from app import logs
from app.networks import attach_network_usage, sort_networks, subnet_details
from tests.test_routes import add_row

HEADERS = {"X-Requested-By": "dashboard"}

NETWORKS_SCHEMA = """
CREATE TABLE IF NOT EXISTS networks (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, driver TEXT, scope TEXT, created_at TEXT,
    internal INTEGER NOT NULL, attachable INTEGER NOT NULL, ingress INTEGER NOT NULL,
    enable_ipv4 INTEGER NOT NULL, enable_ipv6 INTEGER NOT NULL, ipam_driver TEXT,
    subnets TEXT NOT NULL, options TEXT NOT NULL, labels TEXT NOT NULL, containers TEXT NOT NULL,
    compose_project TEXT, last_seen_at TEXT NOT NULL
)
"""


def add_network(db_path, name, nid=None, subnets=(), endpoints=(), driver="bridge", **extra):
    row = {
        "id": nid or (name.encode().hex() * 8)[:64],
        "name": name,
        "driver": driver,
        "scope": "local",
        "created_at": "2026-11-20T10:00:00.000000000+02:00",
        "internal": 0,
        "attachable": 0,
        "ingress": 0,
        "enable_ipv4": 1,
        "enable_ipv6": 0,
        "ipam_driver": "default",
        "subnets": json.dumps(list(subnets)),
        "options": "{}",
        "labels": "{}",
        "containers": json.dumps(list(endpoints)),
        "compose_project": None,
        "last_seen_at": "2026-11-27T10:00:00+00:00",
        **extra,
    }
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute(NETWORKS_SCHEMA)
        conn.execute(
            "INSERT INTO networks VALUES (:id, :name, :driver, :scope, :created_at, :internal, :attachable, "
            ":ingress, :enable_ipv4, :enable_ipv6, :ipam_driver, :subnets, :options, :labels, :containers, "
            ":compose_project, :last_seen_at)",
            row,
        )
    return row["id"]


def subnet(cidr, gateway=None, ip_range=None, in_use=None, available=None):
    return {
        "subnet": cidr,
        "gateway": gateway,
        "ip_range": ip_range,
        "ips_in_use": in_use,
        "ips_available": available,
    }


@pytest.fixture
def host(db_path):
    """Two containers and three networks: one used, one unused, the built-in host network."""
    add_row(db_path, id="c" * 64, name="web", networks=json.dumps(["app_net"]))
    add_row(db_path, id="d" * 64, name="db", networks=json.dumps(["app_net"]), status="exited")
    add_network(
        db_path,
        "app_net",
        subnets=[subnet("172.18.0.0/16", "172.18.0.1", in_use=4, available=65532)],
        endpoints=[{"id": "c" * 64, "name": "web", "ipv4": "172.18.0.2/16", "ipv6": None, "mac": "aa:bb"}],
        compose_project="shop",
    )
    add_network(db_path, "old_net", subnets=[subnet("172.30.0.0/24", "172.30.0.1")])
    add_network(db_path, "host", driver="host")
    return db_path


# --- app/networks.py ---------------------------------------------------------


def test_subnet_details_ipv4():
    d = subnet_details(subnet("172.18.0.0/16", "172.18.0.1"))
    assert (d["version"], d["first"], d["last"], d["usable"]) == (4, "172.18.0.1", "172.18.255.254", "65,534")


def test_subnet_details_ipv6_and_invalid():
    d = subnet_details(subnet("fd00:1::/64"))
    assert (d["version"], d["first"], d["usable"]) == (6, "fd00:1::1", "≈ 2^64")
    assert subnet_details(subnet("not-a-subnet"))["version"] is None


def test_attach_usage_links_by_name_and_keeps_placeholders():
    networks = [
        {
            "id": "n1",
            "name": "bridge",
            "subnets": [],
            "containers": [],
            "labels": {},
            "created_at": None,
        }
    ]
    containers = [
        {"id": "a", "name": "x", "status": "running", "networks": ["bridge"]},
        {"id": "b", "name": "y", "status": "running", "networks": ["container:abc"]},
    ]
    result = {n["name"]: n for n in attach_network_usage(networks, containers)}
    assert result["bridge"]["builtin"] is True
    assert result["bridge"]["remove_command"] is None  # built-in networks are never removable
    assert result["container:abc"]["id"] is None  # not a real network, listed without details
    assert [m["container"]["name"] for m in result["container:abc"]["members"]] == ["y"]


def test_sort_networks_unknown_values_last():
    items = [
        {"name": "b", "driver": None, "members": [], "created_at": None},
        {"name": "a", "driver": "bridge", "members": [1, 2], "created_at": "2026-01-01T00:00:00+00:00"},
    ]
    assert [n["name"] for n in sort_networks(items, "driver", descending=False)] == ["a", "b"]
    assert [n["name"] for n in sort_networks(items, "containers", descending=True)] == ["a", "b"]


# --- pages -------------------------------------------------------------------


def test_list_shows_all_networks_with_filters(host, client):
    html = client.get("/networks").text
    for name in ("app_net", "old_net", "host"):
        assert f'href="/networks/{name}"' in html
    assert "172.18.0.0/16" in html and "172.18.0.1" in html
    assert "172.18.0.2" in html  # IP of the running container
    assert "docker network rm old_net" in html  # unused custom network
    assert "docker network rm host" not in html  # built-in: never removable
    assert "With containers" in html

    used = client.get("/networks", params={"state": "used"}).text
    assert 'href="/networks/app_net"' in used and 'href="/networks/old_net"' not in used

    unused = client.get("/networks", params={"state": "unused"}).text
    assert 'href="/networks/old_net"' in unused and 'href="/networks/app_net"' not in unused
    assert "docker network prune" in unused


def test_list_search_by_subnet_and_ip(host, client):
    assert 'href="/networks/old_net"' in client.get("/networks", params={"q": "172.30"}).text
    by_ip = client.get("/networks", params={"q": "172.18.0.2"}).text
    assert 'href="/networks/app_net"' in by_ip and 'href="/networks/old_net"' not in by_ip


def test_detail_page(host, client):
    html = client.get("/networks/app_net").text
    assert ("app_net".encode().hex() * 8)[:64] in html  # full ID
    assert "172.18.0.1 – 172.18.255.254" in html  # usable range
    assert "65,534" in html and "65,532" in html  # count and free addresses (Docker 29+)
    assert "172.18.0.2" in html and "aa:bb" in html  # running container: IP and MAC
    assert ">db<" in html  # stopped container is listed (without an address)
    assert 'href="/compose/shop"' in html
    assert 'href="/networks/app_net/inspect" target="_blank"' in html
    assert "in use: disconnect" in html

    old = client.get("/networks/old_net").text
    assert "docker network rm old_net" in old
    assert client.get("/networks/nope").status_code == 404


def test_inspect_page_and_request(host, client, trigger_dir):
    page = client.get("/networks/app_net/inspect")
    assert page.status_code == 200
    assert 'data-request-url="/networks/app_net/inspect"' in page.text
    assert 'id="inspect-reveal"' not in page.text  # networks have no environment to unmask
    assert not (trigger_dir / logs.LOGS_SUBDIR).exists()  # the JavaScript sends the request
    assert client.get("/networks/nope/inspect").status_code == 404

    assert client.post("/networks/app_net/inspect").status_code == 403  # header missing
    assert client.post("/networks/nope/inspect", headers=HEADERS).status_code == 404
    response = client.post("/networks/app_net/inspect", headers=HEADERS)
    assert response.status_code == 202
    request_file = trigger_dir / logs.LOGS_SUBDIR / f"{response.json()['request_id']}.request"
    nid = ("app_net".encode().hex() * 8)[:64]
    assert json.loads(request_file.read_text()) == {"network_id": nid, "kind": "network_inspect"}


def test_container_page_shows_ip_addresses(host, client):
    web = client.get(f"/containers/{'c' * 64}").text
    assert "172.18.0.2" in web and "aa:bb" in web and "172.18.0.1" in web
    db = client.get(f"/containers/{'d' * 64}").text
    assert "Addresses are assigned only while the container is running" in db


def test_metrics(host, client):
    text = client.get("/metrics").text
    assert "docker_status_networks 3" in text
    assert "docker_status_networks_unused 2" in text  # old_net and host
