"""Tests for the manual refresh button endpoints and request files."""

import os
import time

import pytest
from fastapi.testclient import TestClient

from app import trigger
from app.main import app
from tests.conftest import BASE_URL

HEADERS = {"X-Requested-By": "dashboard"}


@pytest.fixture
def client():
    return TestClient(app, base_url=BASE_URL)


def request_file(trigger_dir):
    return trigger_dir / trigger.REQUEST_FILENAME


def test_post_without_header_is_rejected(client, trigger_dir):
    response = client.post("/refresh")
    assert response.status_code == 403
    assert not request_file(trigger_dir).exists()


def test_post_creates_request_and_status_is_pending(client, trigger_dir):
    response = client.post("/refresh", headers=HEADERS)

    assert response.status_code == 202
    assert response.json() == {"pending": True, "created": True}
    assert request_file(trigger_dir).exists()
    assert client.get("/refresh/status").json() == {"pending": True}


def test_repeated_clicks_do_not_create_new_requests(client):
    client.post("/refresh", headers=HEADERS)
    second = client.post("/refresh", headers=HEADERS)
    assert second.json() == {"pending": True, "created": False}


def test_status_not_pending_after_collector_clears_request(client, trigger_dir):
    client.post("/refresh", headers=HEADERS)
    request_file(trigger_dir).unlink()  # what the collector does after a pass
    assert client.get("/refresh/status").json() == {"pending": False}


def test_abandoned_request_is_not_pending_and_can_be_replaced(client, trigger_dir):
    trigger_dir.mkdir()
    path = request_file(trigger_dir)
    path.touch()
    old = time.time() - trigger.PENDING_TIMEOUT_SECONDS - 10
    os.utime(path, (old, old))

    assert client.get("/refresh/status").json() == {"pending": False}
    assert client.post("/refresh", headers=HEADERS).json()["created"] is True


def test_page_shows_enabled_button(client):
    html = client.get("/").text
    assert 'id="refresh-button"' in html
    assert 'data-pending="false"' in html
    assert "js/refresh.js" in html


def test_page_shows_disabled_button_while_pending(client):
    client.post("/refresh", headers=HEADERS)
    html = client.get("/").text
    assert 'data-pending="true"' in html
    assert "Collecting…" in html
