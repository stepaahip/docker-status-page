"""Tests for the container health check based on the heartbeat file."""

import os
import time

from app import healthcheck


def test_unhealthy_when_not_configured(monkeypatch):
    monkeypatch.delenv("COLLECTOR_HEARTBEAT_FILE", raising=False)
    assert healthcheck.main() == 1


def test_unhealthy_before_first_pass(tmp_path, monkeypatch):
    monkeypatch.setenv("COLLECTOR_HEARTBEAT_FILE", str(tmp_path / "heartbeat"))
    assert healthcheck.main() == 1


def test_healthy_after_recent_pass(tmp_path, monkeypatch):
    beat = tmp_path / "heartbeat"
    beat.touch()
    monkeypatch.setenv("COLLECTOR_HEARTBEAT_FILE", str(beat))
    assert healthcheck.main() == 0


def test_unhealthy_when_heartbeat_is_old(tmp_path, monkeypatch):
    beat = tmp_path / "heartbeat"
    beat.touch()
    old = time.time() - 600
    os.utime(beat, (old, old))
    monkeypatch.setenv("COLLECTOR_HEARTBEAT_FILE", str(beat))
    monkeypatch.setenv("COLLECTOR_INTERVAL_SECONDS", "30")  # limit = 90 s
    assert healthcheck.main() == 1
