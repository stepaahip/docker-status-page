"""Tests for the Prometheus /metrics output."""

import re

from fastapi.testclient import TestClient

from app.main import app
from app.metrics import render_metrics

NOW = 1_800_000_000.0

# One sample line: name{labels} value
SAMPLE = re.compile(r'^[a-zA-Z_:][a-zA-Z0-9_:]*(\{([a-zA-Z_][a-zA-Z0-9_]*="([^"\\\n]|\\.)*",?)*\})? -?[0-9.e+]+$')


def container(**kw):
    base = {
        "id": "abcdef1234567890", "name": "web", "image": "nginx:1.27", "status": "running",
        "health": "healthy", "compose_project": "shop", "compose_service": "web",
        "cpu_percent": 12.5, "mem_usage_bytes": 1024, "mem_limit_bytes": 4096,
        "size_rw_bytes": 10, "size_root_fs_bytes": 100, "restart_count": 0, "exit_code": 0,
        "oom_killed": False, "started_at": "2026-11-23T10:00:00Z",
        "created_at": "2026-11-23T09:00:00Z", "last_seen_at": "2027-01-15T08:00:00+00:00",
        "labels": {"SECRET": "hidden"},
    }
    base.update(kw)
    return base


def lines_of(text):
    return [line for line in text.splitlines() if line and not line.startswith("#")]


def test_every_line_is_valid_exposition_format():
    text = render_metrics([container(), container(id="x" * 16, name='we"ird\\name')], now=NOW)
    for line in lines_of(text):
        assert SAMPLE.match(line), line
    assert text.endswith("\n")


def test_core_values():
    text = render_metrics([container()], now=NOW)
    assert 'docker_status_container_running{name="web",id="abcdef123456"} 1' in text
    assert 'docker_status_container_cpu_percent{name="web",id="abcdef123456"} 12.5' in text
    assert 'docker_status_container_memory_usage_bytes{name="web",id="abcdef123456"} 1024' in text
    assert 'docker_status_container_health_status{name="web",id="abcdef123456",health="healthy"} 1' in text
    assert 'docker_status_container_health_status{name="web",id="abcdef123456",health="unhealthy"} 0' in text
    assert 'docker_status_containers{status="running"} 1' in text
    assert "docker_status_data_available 1" in text


def test_unknown_values_are_omitted_not_zero():
    text = render_metrics([container(status="exited", cpu_percent=None, mem_usage_bytes=None,
                                     health=None)], now=NOW)
    assert "container_cpu_percent{" not in text
    assert "container_memory_usage_bytes{" not in text
    assert "container_health_status{" not in text   # no healthcheck -> no series
    assert 'docker_status_container_running{name="web",id="abcdef123456"} 0' in text


def test_docker_labels_are_not_exported():
    text = render_metrics([container()], now=NOW)
    assert "SECRET" not in text and "hidden" not in text


def test_label_values_are_escaped():
    text = render_metrics([container(name='a"b\\c')], now=NOW)
    assert 'name="a\\"b\\\\c"' in text


def test_attention_metrics():
    text = render_metrics([container(), container(id="y" * 16, name="bad", health="unhealthy")], now=NOW)
    assert "docker_status_containers_needing_attention 1" in text
    assert 'docker_status_container_needs_attention{name="bad",id="yyyyyyyyyyyy"} 1' in text


def test_no_data():
    text = render_metrics(None, now=NOW)
    assert "docker_status_data_available 0" in text
    assert not [l for l in lines_of(text) if "last_pass_timestamp_seconds" in l]


def test_endpoint_content_type(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_DB_PATH", str(tmp_path / "missing.db"))
    response = TestClient(app).get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain; version=0.0.4")
