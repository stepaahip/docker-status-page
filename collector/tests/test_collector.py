"""Unit tests for pure helper functions in app.collector (no Docker needed)."""

from app.collector import (
    _calculate_cpu_percent,
    _compose_info,
    _extract_memory,
    _extract_networks,
    _normalize_docker_time,
)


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
    stats = _cpu_stats(total=150, pre_total=100, system=2000, pre_system=1000,
                       online_cpus=None)
    stats["cpu_stats"]["cpu_usage"]["percpu_usage"] = [1, 1, 1, 1]
    assert _calculate_cpu_percent(stats) == 20.0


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


# --- Networks --------------------------------------------------------------

def test_networks_from_network_settings():
    attrs = {"NetworkSettings": {"Networks": {"bridge": {}, "app_net": {}}}}
    assert _extract_networks(attrs) == ["bridge", "app_net"]


def test_networks_fallback_to_network_mode():
    attrs = {"NetworkSettings": {"Networks": {}},
             "HostConfig": {"NetworkMode": "myproj_default"}}
    assert _extract_networks(attrs) == ["myproj_default"]


def test_networks_default_mode_is_ignored():
    attrs = {"HostConfig": {"NetworkMode": "default"}}
    assert _extract_networks(attrs) == []


def test_networks_missing_everything():
    assert _extract_networks({}) == []


# --- Compose ---------------------------------------------------------------

def test_compose_labels_detected():
    labels = {"com.docker.compose.project": "shop",
              "com.docker.compose.service": "web"}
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
