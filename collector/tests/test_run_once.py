"""
Tests for one collection pass (run_once) with a fake Docker client.
They check parallel collection and the DB rules for failures and removals.
"""

import pytest
from docker.errors import NotFound

from app import db
from app.main import run_once
from tests.test_db import make_snapshot

OLD_TIME = "2000-01-01T00:00:00+00:00"


class FakeContainer:
    """Minimal stand-in for docker.models.containers.Container."""

    def __init__(self, cid, name, status="running", reload_error=None):
        self.id = cid
        self.name = name
        self.status = status
        self.short_id = cid[:12]
        self._reload_error = reload_error
        self.stats_called = False
        self.attrs = {
            "Id": cid,
            "Config": {"Image": "nginx:1.27", "Labels": {}},
            "State": {"Status": status, "StartedAt": "2026-11-23T10:00:00Z"},
            "Created": "2026-11-23T09:00:00Z",
            "NetworkSettings": {"Networks": {"bridge": {}}},
        }

    def reload(self):
        if self._reload_error:
            raise self._reload_error

    def stats(self, stream=False):
        self.stats_called = True
        return {
            "cpu_stats": {"cpu_usage": {"total_usage": 200}, "system_cpu_usage": 2000, "online_cpus": 1},
            "precpu_stats": {"cpu_usage": {"total_usage": 100}, "system_cpu_usage": 1000},
            "memory_stats": {"usage": 100, "limit": 400},
            "networks": {"eth0": {"rx_bytes": 1000, "tx_bytes": 500}},
            "blkio_stats": {"io_service_bytes_recursive": [{"op": "read", "value": 4096}]},
            "pids_stats": {"current": 3},
        }


class FakeApi:
    """Low-level API part: container sizes, images, volumes, networks."""

    def __init__(self, size_rows, image_rows=None, volume_rows=None, networks=None):
        self._size_rows = size_rows
        self._image_rows = image_rows or []
        self._volume_rows = volume_rows or []
        # network ID -> full `docker network inspect` result
        self._networks = networks or {}
        self.inspected = []

    def containers(self, all=False, size=False):
        return self._size_rows

    def images(self):
        return self._image_rows

    def inspect_image(self, image_id):
        self.inspected.append(image_id)
        return {"Architecture": "amd64", "Os": "linux"}

    def volumes(self):
        return {"Volumes": self._volume_rows, "Warnings": None}

    def networks(self):
        return [{"Id": nid, "Name": n["Name"]} for nid, n in self._networks.items()]

    def inspect_network(self, network_id):
        return self._networks[network_id]


class FakeClient:
    def __init__(
        self,
        containers=None,
        list_error=None,
        size_rows=None,
        image_rows=None,
        volume_rows=None,
        networks=None,
    ):
        self._containers = containers or []
        self._list_error = list_error
        self.containers = self  # so client.containers.list() works
        self.api = FakeApi(size_rows or [], image_rows, volume_rows, networks)

    def list(self, all=False):
        if self._list_error:
            raise self._list_error
        return self._containers


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "test.db")
    db.init_schema(connection)
    yield connection
    connection.close()


def ids(conn):
    return sorted(r["id"] for r in db.fetch_containers(conn))


def test_running_container_saved_with_metrics(conn):
    stats = run_once(FakeClient([FakeContainer("a1", "web")]), conn, max_workers=2)

    [row] = db.fetch_containers(conn)
    assert row["cpu_percent"] == 10.0
    assert row["mem_percent"] == 25.0
    assert (row["net_rx_bytes"], row["net_tx_bytes"]) == (1000, 500)
    assert (row["block_read_bytes"], row["block_write_bytes"]) == (4096, 0)
    assert (row["pids"], row["pids_limit"]) == (3, None)
    assert (stats.found, stats.saved, stats.failed, stats.removed) == (1, 1, 0, 0)


def test_stopped_container_has_no_metrics_and_no_stats_call(conn):
    c = FakeContainer("s1", "worker", status="exited")
    run_once(FakeClient([c]), conn, max_workers=2)

    [row] = db.fetch_containers(conn)
    assert row["status"] == "exited"
    assert row["cpu_percent"] is None
    assert row["mem_usage_bytes"] is None
    assert row["net_rx_bytes"] is None and row["pids"] is None
    assert c.stats_called is False


def test_many_containers_collected_in_parallel(conn):
    containers = [FakeContainer(f"id{i:02}", f"c{i:02}") for i in range(25)]
    stats = run_once(FakeClient(containers), conn, max_workers=4)

    assert stats.saved == 25
    assert len(db.fetch_containers(conn)) == 25


def test_docker_list_failure_raises_and_keeps_db(conn):
    db.upsert_snapshot(conn, make_snapshot(id="keep"), OLD_TIME)
    conn.commit()

    with pytest.raises(ConnectionError):
        run_once(FakeClient(list_error=ConnectionError("socket")), conn, max_workers=2)

    assert ids(conn) == ["keep"]


def test_removed_container_row_is_deleted(conn):
    db.upsert_snapshot(conn, make_snapshot(id="gone"), OLD_TIME)
    conn.commit()

    stats = run_once(FakeClient([FakeContainer("a1", "web")]), conn, max_workers=2)

    assert ids(conn) == ["a1"]
    assert stats.removed == 1


def test_container_disappearing_during_collection_is_dropped(conn):
    db.upsert_snapshot(conn, make_snapshot(id="race"), OLD_TIME)
    conn.commit()
    c = FakeContainer("race", "race", reload_error=NotFound("no such container"))

    stats = run_once(FakeClient([c]), conn, max_workers=2)

    assert ids(conn) == []
    assert (stats.saved, stats.failed) == (0, 0)


def test_unexpected_error_keeps_previous_row(conn):
    db.upsert_snapshot(conn, make_snapshot(id="flaky", status="running"), OLD_TIME)
    conn.commit()
    c = FakeContainer("flaky", "flaky", reload_error=RuntimeError("boom"))

    stats = run_once(FakeClient([c, FakeContainer("ok1", "ok")]), conn, max_workers=2)

    assert ids(conn) == ["flaky", "ok1"]
    assert stats.failed == 1
    flaky = next(r for r in db.fetch_containers(conn) if r["id"] == "flaky")
    assert flaky["status"] == "running"  # old data kept
    assert flaky["last_seen_at"] != OLD_TIME  # but marked as seen


def test_unavailable_stats_saved_as_null(conn):
    def broken_stats(stream=False):
        raise RuntimeError("stats timeout")

    c = FakeContainer("n1", "nostats")
    c.stats = broken_stats

    stats = run_once(FakeClient([c]), conn, max_workers=2)

    [row] = db.fetch_containers(conn)
    assert stats.saved == 1
    assert row["status"] == "running"
    assert row["cpu_percent"] is None  # None, never 0
    assert row["mem_usage_bytes"] is None


def test_sizes_saved_when_enabled(conn):
    client = FakeClient(
        [FakeContainer("a1", "web")], size_rows=[{"Id": "a1", "SizeRw": 42, "SizeRootFs": 4200}]
    )

    run_once(client, conn, max_workers=2, collect_size=True)

    [row] = db.fetch_containers(conn)
    assert (row["size_rw_bytes"], row["size_root_fs_bytes"]) == (42, 4200)


def test_sizes_not_requested_when_disabled(conn):
    client = FakeClient(
        [FakeContainer("a1", "web")], size_rows=[{"Id": "a1", "SizeRw": 42, "SizeRootFs": 4200}]
    )

    run_once(client, conn, max_workers=2, collect_size=False)

    [row] = db.fetch_containers(conn)
    assert row["size_rw_bytes"] is None


def test_state_fields_saved(conn):
    c = FakeContainer("x1", "crashy", status="exited")
    c.attrs["State"].update(
        {
            "ExitCode": 137,
            "OOMKilled": True,
            "FinishedAt": "2026-11-23T11:00:00Z",
            "Health": {"Status": "unhealthy"},
        }
    )
    c.attrs["RestartCount"] = 4
    c.attrs["NetworkSettings"]["Ports"] = {"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8080"}]}

    run_once(FakeClient([c]), conn, max_workers=1)

    [row] = db.fetch_containers(conn)
    assert row["exit_code"] == 137
    assert row["oom_killed"] is True
    assert row["health"] == "unhealthy"
    assert row["restart_count"] == 4
    assert row["finished_at"] == "2026-11-23T11:00:00Z"
    assert row["ports"] == [
        {"container_port": 80, "protocol": "tcp", "host_ip": "0.0.0.0", "host_port": 8080}
    ]


def health_entry(n, exit_code=1, output="curl: (7) Failed to connect"):
    return {
        "Start": f"2026-11-23T11:00:0{n}.123456789+02:00",
        "End": f"2026-11-23T11:00:0{n}.523456789+02:00",
        "ExitCode": exit_code,
        "Output": output,
    }


def test_health_log_saved_newest_first_and_capped(conn):
    c = FakeContainer("h1", "web")
    c.attrs["State"]["Health"] = {
        "Status": "unhealthy",
        "FailingStreak": 3,
        # Docker keeps them oldest first; 6 entries, only the newest 5 are kept
        "Log": [health_entry(n) for n in range(5)] + [health_entry(5, output="  é" * 1000 + "\n")],
    }

    run_once(FakeClient([c]), conn, max_workers=1)

    [row] = db.fetch_containers(conn)
    assert row["health_failing_streak"] == 3
    log = row["health_log"]
    assert len(log) == 5
    assert log[0]["start"] == "2026-11-23T11:00:05.123456789+02:00"  # newest first
    assert log[-1]["start"].startswith("2026-11-23T11:00:01")
    assert log[1] == {
        "start": "2026-11-23T11:00:04.123456789+02:00",
        "end": "2026-11-23T11:00:04.523456789+02:00",
        "exit_code": 1,
        "output": "curl: (7) Failed to connect",
        "truncated": False,
    }
    # Long output: cut to 1 KB without breaking a character, marked as truncated
    assert log[0]["truncated"] is True
    assert len(log[0]["output"].encode("utf-8")) <= 1024
    assert log[0]["output"].startswith("é")


def test_no_healthcheck_means_empty_health_log(conn):
    run_once(FakeClient([FakeContainer("n1", "plain")]), conn, max_workers=1)

    [row] = db.fetch_containers(conn)
    assert row["health_log"] == []
    assert row["health_failing_streak"] == 0


def image_row(image_id, tags=("nginx:1.27",)):
    return {
        "Id": image_id,
        "RepoTags": list(tags),
        "RepoDigests": [],
        "Created": 1795489952,
        "Size": 1000,
        "Labels": None,
    }


def volume_row(name):
    return {
        "Name": name,
        "Driver": "local",
        "Scope": "local",
        "Labels": None,
        "Options": None,
        "CreatedAt": "2026-11-23T10:00:00Z",
        "Mountpoint": "/var/lib/docker/x",
    }


def test_images_and_volumes_saved_and_removed(conn):
    client = FakeClient(
        image_rows=[image_row("sha256:a"), image_row("sha256:b", tags=[])],
        volume_rows=[volume_row("data"), volume_row("old")],
    )
    stats = run_once(client, conn, max_workers=2)
    assert (stats.images, stats.volumes) == (2, 2)
    assert sorted(client.api.inspected) == ["sha256:a", "sha256:b"]

    # Next pass: one image and one volume are gone; known images are not inspected again
    client = FakeClient(image_rows=[image_row("sha256:a")], volume_rows=[volume_row("data")])
    run_once(client, conn, max_workers=2)
    assert client.api.inspected == []
    images = db.fetch_images(conn)
    assert [i["id"] for i in images] == ["sha256:a"]
    assert images[0]["architecture"] == "amd64"
    volumes = db.fetch_volumes(conn)
    assert [v["name"] for v in volumes] == ["data"]
    assert "mountpoint" not in volumes[0]  # host path is never stored


def test_container_image_id_saved(conn):
    container = FakeContainer("c1", "web")
    container.attrs["Image"] = "sha256:abc"
    run_once(FakeClient([container]), conn, max_workers=1)
    assert db.fetch_containers(conn)[0]["image_id"] == "sha256:abc"


def test_measure_disk_usage_failure_is_not_fatal(conn, caplog):
    from app.main import measure_disk_usage

    class BrokenClient:
        def df(self):
            raise ConnectionError("docker gone")

    assert measure_disk_usage(BrokenClient(), conn) is False
    assert "Could not measure disk usage" in caplog.text


def network(name, subnets=(), containers=None, **extra):
    """A `docker network inspect` result like Docker 29 returns it."""
    return {
        "Name": name,
        "Driver": "bridge",
        "Scope": "local",
        "Created": "2026-11-27T10:00:00.000000000+02:00",
        "EnableIPv4": True,
        "EnableIPv6": False,
        "IPAM": {"Driver": "default", "Config": [{"Subnet": s, "Gateway": g} for s, g in subnets]},
        "Internal": False,
        "Attachable": False,
        "Ingress": False,
        "Options": {},
        "Labels": {},
        "Containers": containers or {},
        **extra,
    }


def test_networks_saved_and_removed(conn):
    nets = {
        "n1": network(
            "app_default",
            subnets=[("172.18.0.0/16", "172.18.0.1")],
            containers={
                "c2": {"Name": "web", "IPv4Address": "172.18.0.3/16", "IPv6Address": "", "MacAddress": "aa"},
                "c1": {"Name": "db", "IPv4Address": "172.18.0.2/16", "IPv6Address": "", "MacAddress": "bb"},
            },
            Labels={"com.docker.compose.project": "app"},
            Status={"IPAM": {"Subnets": {"172.18.0.0/16": {"IPsInUse": 5, "DynamicIPsAvailable": 65531}}}},
        ),
        "n2": network("old_net"),
    }
    stats = run_once(FakeClient(networks=nets), conn, max_workers=1)
    assert stats.networks == 2

    saved = {n["name"]: n for n in db.fetch_networks(conn)}
    app = saved["app_default"]
    assert app["id"] == "n1"
    assert app["compose_project"] == "app"
    assert app["subnets"] == [
        {
            "subnet": "172.18.0.0/16",
            "gateway": "172.18.0.1",
            "ip_range": None,
            "ips_in_use": 5,
            "ips_available": 65531,
        }
    ]
    # Sorted by container name; empty IPv6 is stored as None
    assert [(c["name"], c["ipv4"], c["ipv6"]) for c in app["containers"]] == [
        ("db", "172.18.0.2/16", None),
        ("web", "172.18.0.3/16", None),
    ]
    assert app["enable_ipv4"] == 1 and app["enable_ipv6"] == 0

    # Next pass: old_net was removed from Docker
    run_once(FakeClient(networks={"n1": nets["n1"]}), conn, max_workers=1)
    assert [n["name"] for n in db.fetch_networks(conn)] == ["app_default"]


def test_network_without_status_and_secret_options(conn):
    nets = {
        "n1": network(
            "macvlan_net",
            subnets=[("10.0.0.0/24", "")],
            Options={"parent": "eth0", "password": "x"},
        )
    }
    run_once(FakeClient(networks=nets), conn, max_workers=1)
    net = db.fetch_networks(conn)[0]
    assert net["subnets"][0]["gateway"] is None
    assert net["subnets"][0]["ips_in_use"] is None  # older Docker: no Status.IPAM
    assert net["options"] == {"parent": "eth0", "password": "***"}


def test_startup_message():
    from app.main import startup_message

    build = {"version": "1.0.0", "revision": "abc1234", "build_date": ""}
    assert startup_message(build, 30, 8) == "Collector 1.0.0 (abc1234) started: interval=30s workers=8"
    dev = {"version": "dev", "revision": "", "build_date": ""}
    assert startup_message(dev, 10, 2) == "Collector dev (unknown commit) started: interval=10s workers=2"
