"""Tests for manual refresh requests and the interruptible wait between passes."""

import threading
import time

from app import trigger
from app.main import wait_for_next_pass


def test_request_and_clear(tmp_path):
    assert trigger.is_requested(tmp_path) is False
    (tmp_path / trigger.REQUEST_FILENAME).touch()
    assert trigger.is_requested(tmp_path) is True

    trigger.clear(tmp_path)
    assert trigger.is_requested(tmp_path) is False
    trigger.clear(tmp_path)  # clearing twice must not fail


def test_missing_trigger_dir_means_no_request(tmp_path):
    assert trigger.is_requested(tmp_path / "does-not-exist") is False


def test_wait_runs_full_interval_without_request(tmp_path):
    started = time.monotonic()
    wait_for_next_pass(threading.Event(), 0.3, tmp_path, poll_seconds=0.05)
    assert time.monotonic() - started >= 0.3


def test_wait_returns_early_on_manual_request(tmp_path):
    stop = threading.Event()
    timer = threading.Timer(0.1, (tmp_path / trigger.REQUEST_FILENAME).touch)
    timer.start()

    started = time.monotonic()
    wait_for_next_pass(stop, 30, tmp_path, poll_seconds=0.05)
    timer.join()

    assert time.monotonic() - started < 2


def test_wait_returns_early_on_stop(tmp_path):
    stop = threading.Event()
    threading.Timer(0.1, stop.set).start()

    started = time.monotonic()
    wait_for_next_pass(stop, 30, tmp_path, poll_seconds=0.05)

    assert time.monotonic() - started < 2
