"""Unit tests for pure helper functions in app.collector (no Docker needed)."""

from app.collector import (
    _calculate_cpu_percent,
    _compose_info,
    _extract_io,
    _extract_memory,
    _extract_mounts,
    _extract_networks,
    _extract_ports,
    _normalize_docker_time,
    _pids_limit,
    apply_sizes,
    fetch_container_sizes,
)
from tests.test_db import make_snapshot

# --- CPU -------------------------------------------------------------------


def _cpu_stats(total, pre_total, system, pre_system, online_cpus=2):
    return {
        "cpu_stats": {
            "cpu_usage": {"total_usage": total},
            "system_cpu_usage": system,
            "online_cpus": online_cpus,
        },
        "precpu_stats": {
            "cpu_usage": {"total_usage": pre_total},
            "system_cpu_usage": pre_system,
        },
    }


def test_cpu_percent_normal_case():
    # cpu_delta=50, system_delta=1000, 2 CPUs -> 50/1000*2*100 = 10%
    stats = _cpu_stats(total=150, pre_total=100, system=2000, pre_system=1000)
    assert _calculate_cpu_percent(stats) == 10.0


def test_cpu_percent_missing_precpu_returns_none():
    # First sample: Docker may not provide previous counters
    stats = {"cpu_stats": {"cpu_usage": {"total_usage": 100}}, "precpu_stats": {}}
    assert _calculate_cpu_percent(stats) is None


def test_cpu_percent_zero_system_delta_returns_none():
    stats = _cpu_stats(total=150, pre_total=100, system=1000, pre_system=1000)
    assert _calculate_cpu_percent(stats) is None


def test_cpu_percent_falls_back_to_percpu_length():
    stats = _cpu_stats(total=150, pre_total=100, system=2000, pre_system=1000, online_cpus=None)
    stats["cpu_stats"]["cpu_usage"]["percpu_usage"] = [1, 1, 1, 1]
    assert _calculate_cpu_percent(stats) == 20.0


def test_cpu_percent_unknown_cpu_count_returns_none():
    # No online_cpus and no per-CPU list (cgroup v2): unknown, not 0%
    stats = _cpu_stats(total=150, pre_total=100, system=2000, pre_system=1000, online_cpus=None)
    assert _calculate_cpu_percent(stats) is None


def test_cpu_percent_empty_stats_returns_none():
    assert _calculate_cpu_percent({}) is None


# --- Memory ----------------------------------------------------------------


def test_memory_normal_case():
    stats = {"memory_stats": {"usage": 256, "limit": 1024}}
    assert _extract_memory(stats) == (256, 1024, 25.0)


def test_memory_missing_returns_nones():
    # Stopped containers return empty memory_stats
    assert _extract_memory({"memory_stats": {}}) == (None, None, None)
    assert _extract_memory({}) == (None, None, None)


def test_memory_zero_limit_returns_nones():
    stats = {"memory_stats": {"usage": 256, "limit": 0}}
    assert _extract_memory(stats) == (None, None, None)


# --- Network and block I/O, PIDs -------------------------------------------


def test_io_sums_interfaces_and_block_devices():
    stats = {
        "networks": {"eth0": {"rx_bytes": 100, "tx_bytes": 10}, "eth1": {"rx_bytes": 50, "tx_bytes": 5}},
        "blkio_stats": {
            "io_service_bytes_recursive": [
                {"major": 8, "minor": 0, "op": "read", "value": 1000},
                {"major": 8, "minor": 16, "op": "read", "value": 24},
                {"major": 8, "minor": 0, "op": "write", "value": 2000},
                {"major": 8, "minor": 0, "op": "Total", "value": 3000},  # cgroup v1 extra rows
            ]
        },
        "pids_stats": {"current": 7, "limit": 100},
    }
    io = _extract_io(stats)
    assert (io.net_rx_bytes, io.net_tx_bytes) == (150, 15)
    assert (io.block_read_bytes, io.block_write_bytes) == (1024, 2000)
    assert io.pids == 7


def test_io_cgroup_v1_capitalised_ops():
    entries = [{"op": "Read", "value": 5}, {"op": "Write", "value": 6}]
    io = _extract_io({"blkio_stats": {"io_service_bytes_recursive": entries}})
    assert (io.block_read_bytes, io.block_write_bytes) == (5, 6)


def test_io_unknown_values_are_none_not_zero():
    # Host network: no "networks"; no block I/O reported (null list); no PIDs limit
    io = _extract_io({"blkio_stats": {"io_service_bytes_recursive": None}, "pids_stats": {"current": 2}})
    assert io.net_rx_bytes is None and io.net_tx_bytes is None
    assert io.block_read_bytes is None and io.block_write_bytes is None
    assert io.pids == 2
    assert _extract_io({}) == _extract_io({"networks": {}, "pids_stats": {}})


def test_pids_limit_only_when_set():
    assert _pids_limit({"HostConfig": {"PidsLimit": 200}}) == 200
    for unset in (None, 0, -1):  # Docker versions write "no limit" differently
        assert _pids_limit({"HostConfig": {"PidsLimit": unset}}) is None
    assert _pids_limit({}) is None


# --- Networks --------------------------------------------------------------


def test_networks_from_network_settings():
    attrs = {"NetworkSettings": {"Networks": {"bridge": {}, "app_net": {}}}}
    assert _extract_networks(attrs) == ["bridge", "app_net"]


def test_networks_fallback_to_network_mode():
    attrs = {"NetworkSettings": {"Networks": {}}, "HostConfig": {"NetworkMode": "myproj_default"}}
    assert _extract_networks(attrs) == ["myproj_default"]


def test_networks_default_mode_is_ignored():
    attrs = {"HostConfig": {"NetworkMode": "default"}}
    assert _extract_networks(attrs) == []


def test_networks_missing_everything():
    assert _extract_networks({}) == []


# --- Compose ---------------------------------------------------------------


def test_compose_labels_detected():
    labels = {"com.docker.compose.project": "shop", "com.docker.compose.service": "web"}
    assert _compose_info(labels) == (True, "shop", "web")


def test_no_compose_labels():
    assert _compose_info({"maintainer": "me"}) == (False, None, None)


# --- Timestamps ------------------------------------------------------------


def test_zero_docker_time_becomes_none():
    assert _normalize_docker_time("0001-01-01T00:00:00Z") is None


def test_real_docker_time_is_kept():
    ts = "2026-11-22T10:15:30.123456789Z"
    assert _normalize_docker_time(ts) == ts


def test_missing_time_becomes_none():
    assert _normalize_docker_time(None) is None
    assert _normalize_docker_time("") is None


# --- Mounts ----------------------------------------------------------------


def test_mounts_bind_volume_tmpfs():
    attrs = {
        "Mounts": [
            {"Type": "bind", "Source": "/srv/app/config", "Destination": "/config", "RW": False},
            {
                "Type": "volume",
                "Name": "pgdata",
                "Source": "/var/lib/docker/volumes/pgdata/_data",
                "Destination": "/var/lib/postgresql/data",
                "RW": True,
            },
            {"Type": "tmpfs", "Destination": "/tmp", "RW": True},
        ]
    }
    assert _extract_mounts(attrs) == [
        {
            "type": "bind",
            "name": None,
            "source": "/srv/app/config",
            "destination": "/config",
            "read_only": True,
        },
        # internal Docker path of a volume is not kept
        {
            "type": "volume",
            "name": "pgdata",
            "source": None,
            "destination": "/var/lib/postgresql/data",
            "read_only": False,
        },
        {"type": "tmpfs", "name": None, "source": None, "destination": "/tmp", "read_only": False},
    ]


def test_mounts_missing():
    assert _extract_mounts({}) == []
    assert _extract_mounts({"Mounts": None}) == []


# --- Sizes -----------------------------------------------------------------


class _FakeApi:
    def __init__(self, rows=None, error=None):
        self.rows, self.error = rows or [], error

    def containers(self, all=False, size=False):
        if self.error:
            raise self.error
        return self.rows


class _FakeClient:
    def __init__(self, api):
        self.api = api


def test_fetch_sizes():
    api = _FakeApi(
        [
            {"Id": "a", "SizeRw": 10, "SizeRootFs": 100},
            {"Id": "b"},  # sizes missing
            {"Id": "c", "SizeRootFs": 300},
        ]
    )  # SizeRw omitted = 0
    assert fetch_container_sizes(_FakeClient(api)) == {
        "a": (10, 100),
        "b": (None, None),
        "c": (0, 300),
    }


def test_fetch_sizes_error_returns_empty():
    api = _FakeApi(error=RuntimeError("timeout"))
    assert fetch_container_sizes(_FakeClient(api)) == {}


def test_apply_sizes():
    snap = make_snapshot(id="a")
    assert apply_sizes(snap, {"a": (10, 100)}).size_rw_bytes == 10
    unknown = apply_sizes(snap, {})
    assert (unknown.size_rw_bytes, unknown.size_root_fs_bytes) == (None, None)


# --- Ports and state -------------------------------------------------------


def test_ports_published_and_unpublished():
    attrs = {
        "NetworkSettings": {
            "Ports": {
                "5000/tcp": [{"HostIp": "0.0.0.0", "HostPort": "5000"}, {"HostIp": "::", "HostPort": "5000"}],
                "80/tcp": None,  # exposed, not published
                "53/udp": [{"HostIp": "127.0.0.1", "HostPort": "5353"}],
            }
        }
    }
    assert _extract_ports(attrs) == [
        {"container_port": 5000, "protocol": "tcp", "host_ip": "0.0.0.0", "host_port": 5000},
        {"container_port": 5000, "protocol": "tcp", "host_ip": "::", "host_port": 5000},
        {"container_port": 53, "protocol": "udp", "host_ip": "127.0.0.1", "host_port": 5353},
    ]


def test_ports_missing():
    assert _extract_ports({}) == []
    assert _extract_ports({"NetworkSettings": {"Ports": None}}) == []
