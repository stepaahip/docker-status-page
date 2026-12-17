"""Tests for the Prometheus /metrics output."""

import re

from fastapi.testclient import TestClient

from app.main import app
from app.metrics import render_metrics
from tests.conftest import BASE_URL

NOW = 1_800_000_000.0

# One sample line: name{labels} value
SAMPLE = re.compile(
    r'^[a-zA-Z_:][a-zA-Z0-9_:]*(\{([a-zA-Z_][a-zA-Z0-9_]*="([^"\\\n]|\\.)*",?)*\})? -?[0-9.e+]+$'
)


def container(**kw):
    base = {
        "id": "abcdef1234567890",
        "name": "web",
        "image": "nginx:1.27",
        "status": "running",
        "health": "healthy",
        "compose_project": "shop",
        "compose_service": "web",
        "cpu_percent": 12.5,
        "mem_usage_bytes": 1024,
        "mem_limit_bytes": 4096,
        "size_rw_bytes": 10,
        "size_root_fs_bytes": 100,
        "restart_count": 0,
        "exit_code": 0,
        "oom_killed": False,
        "started_at": "2026-11-23T10:00:00Z",
        "created_at": "2026-11-23T09:00:00Z",
        "last_seen_at": "2027-01-15T08:00:00+00:00",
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


def test_io_and_pids_metrics():
    text = render_metrics(
        [container(net_rx_bytes=100, net_tx_bytes=50, block_read_bytes=7, block_write_bytes=8, pids=4)],
        now=NOW,
    )
    ids = '{name="web",id="abcdef123456"}'
    assert "# TYPE docker_status_container_network_receive_bytes_total counter" in text
    assert f"docker_status_container_network_receive_bytes_total{ids} 100" in text
    assert f"docker_status_container_network_transmit_bytes_total{ids} 50" in text
    assert f"docker_status_container_block_read_bytes_total{ids} 7" in text
    assert f"docker_status_container_block_write_bytes_total{ids} 8" in text
    assert f"docker_status_container_pids{ids} 4" in text
    assert "container_pids_limit{" not in text  # no limit -> no series


def test_unknown_values_are_omitted_not_zero():
    text = render_metrics(
        [container(status="exited", cpu_percent=None, mem_usage_bytes=None, health=None)], now=NOW
    )
    assert "container_cpu_percent{" not in text
    assert "container_memory_usage_bytes{" not in text
    assert "container_network_receive_bytes_total{" not in text
    assert "container_pids{" not in text
    assert "container_health_status{" not in text  # no healthcheck -> no series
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
    assert not [line for line in lines_of(text) if "last_pass_timestamp_seconds" in line]


def test_endpoint_content_type(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_DB_PATH", str(tmp_path / "missing.db"))
    response = TestClient(app, base_url=BASE_URL).get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain; version=0.0.4")


# --- images and volumes ----------------------------------------------------


def joined_image(image_id, size, tags=("app:1",), used=False):
    return {
        "id": image_id,
        "tags": list(tags),
        "size_bytes": size,
        "dangling": not tags,
        "containers": [{"name": "web"}] if used else [],
    }


def joined_volume(name, size=None, used=False, anonymous=False):
    return {
        "name": name,
        "size_bytes": size,
        "anonymous": anonymous,
        "containers": [{"name": "web"}] if used else [],
    }


INVENTORY = dict(
    images=[
        joined_image("sha256:a", 100, used=True),
        joined_image("sha256:b", 50),
        joined_image("sha256:c", 30, tags=()),
    ],
    volumes=[
        joined_volume("data", 2048, used=True),
        joined_volume("f" * 64, 512, anonymous=True),
        joined_volume("nfs_share"),
    ],
    host_usage={"image_layers_bytes": {"value": 150, "measured_at": "2027-01-15T08:00:00+00:00"}},
)


def test_image_and_volume_totals():
    text = render_metrics([container()], now=NOW, **INVENTORY)
    for expected in (
        "docker_status_images 3",
        "docker_status_images_size_bytes 180",
        "docker_status_images_disk_usage_bytes 150",
        "docker_status_images_unused 2",
        "docker_status_images_unused_size_bytes 80",
        "docker_status_images_dangling 1",
        "docker_status_images_dangling_size_bytes 30",
        "docker_status_volumes 3",
        "docker_status_volumes_unused 2",
        "docker_status_volumes_anonymous 1",
        "docker_status_volumes_size_bytes 2560",
        "docker_status_volumes_unused_size_bytes 512",
        'docker_status_volume_size_bytes{name="data"} 2048',
    ):
        assert expected in text.splitlines(), expected
    assert "docker_status_disk_usage_measured_timestamp_seconds " in text
    # Not measured (e.g. NFS driver): no sample instead of 0
    assert 'volume_size_bytes{name="nfs_share"}' not in text
    for line in lines_of(text):
        assert SAMPLE.match(line), line


def test_inventory_without_data_has_no_samples():
    text = render_metrics([container()], now=NOW)
    assert "# TYPE docker_status_images gauge" in text
    assert not any(
        line.startswith(("docker_status_images", "docker_status_volume")) for line in lines_of(text)
    )


def test_endpoint_exports_images_and_volumes(tmp_path, monkeypatch):
    from tests.test_images import setup_images
    from tests.test_volumes import add_volume

    db_path = tmp_path / "docker_status.db"
    monkeypatch.setenv("DASHBOARD_DB_PATH", str(db_path))
    setup_images(db_path)  # 3 images, container "web" uses one
    add_volume(db_path, "shop_static", size=2048)  # mounted by "web"
    add_volume(db_path, "old_data", size=100)

    text = TestClient(app, base_url=BASE_URL).get("/metrics").text
    lines = text.splitlines()
    assert "docker_status_images 3" in lines and "docker_status_images_unused 2" in lines
    assert "docker_status_volumes_unused 1" in lines
    assert 'docker_status_volume_size_bytes{name="old_data"} 100' in lines
