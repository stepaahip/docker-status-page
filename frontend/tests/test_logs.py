"""Tests for the container logs page and the request/result files."""

import json
import os
import time

import pytest

from app import logs
from tests.test_routes import add_row

HEADERS = {"X-Requested-By": "dashboard"}
CID = "a" * 64


def logs_dir(trigger_dir):
    return trigger_dir / logs.LOGS_SUBDIR


def finish(trigger_dir, request_id, text=b"", result=None):
    """Do what the collector does after reading the logs."""
    d = logs_dir(trigger_dir)
    (d / f"{request_id}.request").unlink()
    result = result or {"status": "ok", "truncated": False, "bytes": len(text)}
    if result["status"] == "ok":
        (d / f"{request_id}.log").write_bytes(text)
    (d / f"{request_id}.json").write_text(json.dumps(result))


def test_detail_page_links_to_logs_but_loads_nothing(db_path, client, trigger_dir):
    add_row(db_path, id=CID)
    html = client.get(f"/containers/{CID}").text
    assert f'href="/containers/{CID}/logs?lines=100"' in html
    assert 'target="_blank"' in html
    assert not logs_dir(trigger_dir).exists()  # no request just by opening the page


def test_logs_page(db_path, client, trigger_dir):
    add_row(db_path, id=CID, name="web")
    response = client.get(f"/containers/{CID}/logs", params={"lines": "500"})
    assert response.status_code == 200
    assert 'data-initial-lines="500"' in response.text
    assert 'http-equiv="refresh"' not in response.text  # no auto-reload
    assert not logs_dir(trigger_dir).exists()  # the page itself requests nothing

    bad = client.get(f"/containers/{CID}/logs", params={"lines": "999"})
    assert 'data-initial-lines=""' in bad.text
    assert client.get("/containers/nope/logs").status_code == 404


def test_request_needs_header_valid_lines_and_known_container(db_path, client, trigger_dir):
    add_row(db_path, id=CID)
    assert client.post(f"/containers/{CID}/logs?lines=100").status_code == 403
    assert client.post(f"/containers/{CID}/logs?lines=7", headers=HEADERS).status_code == 400
    assert client.post("/containers/nope/logs?lines=100", headers=HEADERS).status_code == 404
    assert not logs_dir(trigger_dir).exists() or not any(logs_dir(trigger_dir).iterdir())


def test_full_flow_pending_ok_then_deleted(db_path, client, trigger_dir):
    add_row(db_path, id=CID)
    response = client.post(f"/containers/{CID}/logs?lines=all", headers=HEADERS)
    assert response.status_code == 202
    request_id = response.json()["request_id"]

    request_file = logs_dir(trigger_dir) / f"{request_id}.request"
    assert json.loads(request_file.read_text()) == {"container_id": CID, "lines": "all"}
    assert client.get(f"/logs/{request_id}").status_code == 202  # still pending

    finish(trigger_dir, request_id, b"2026-11-23T10:00:00Z <b>hello</b>\n")
    result = client.get(f"/logs/{request_id}")
    assert result.status_code == 200
    assert result.headers["content-type"].startswith("text/plain")
    assert result.headers["x-content-type-options"] == "nosniff"
    assert result.headers["x-logs-truncated"] == "0"
    assert result.text == "2026-11-23T10:00:00Z <b>hello</b>\n"

    # Shown once: a new view reads fresh logs through a new request
    assert list(logs_dir(trigger_dir).iterdir()) == []
    assert client.get(f"/logs/{request_id}").status_code == 404


def test_error_result(db_path, client, trigger_dir):
    add_row(db_path, id=CID)
    request_id = client.post(f"/containers/{CID}/logs?lines=100", headers=HEADERS).json()["request_id"]
    finish(trigger_dir, request_id, result={"status": "error", "message": "driver cannot be read"})

    response = client.get(f"/logs/{request_id}")
    assert response.status_code == 502
    assert response.json() == {"error": "driver cannot be read"}


def test_too_many_pending_requests(db_path, client):
    add_row(db_path, id=CID)
    for _ in range(logs.MAX_PENDING_REQUESTS):
        assert client.post(f"/containers/{CID}/logs?lines=100", headers=HEADERS).status_code == 202
    assert client.post(f"/containers/{CID}/logs?lines=100", headers=HEADERS).status_code == 429


def test_old_requests_do_not_count_as_pending(tmp_path):
    d = tmp_path / "logs"
    d.mkdir()
    old = d / "x.request"
    old.write_text("{}")
    past = time.time() - logs.REQUEST_TTL_SECONDS - 1
    os.utime(old, (past, past))
    assert logs.pending_count(d) == 0


@pytest.mark.parametrize("request_id", ["../../etc/passwd", "ABC", "0" * 31])
def test_invalid_request_ids_are_unknown(client, trigger_dir, request_id):
    assert logs.get_result(trigger_dir, request_id).state == "unknown"
    assert client.get(f"/logs/{request_id}").status_code == 404


# --- Container inspect (same request/result files, kind "inspect") ----------


def test_detail_page_links_to_inspect(db_path, client, trigger_dir):
    add_row(db_path, id=CID)
    html = client.get(f"/containers/{CID}").text
    assert "Container inspect (new tab):" in html
    assert f'href="/containers/{CID}/inspect" target="_blank"' in html
    assert not logs_dir(trigger_dir).exists()  # nothing requested just by opening the page


def test_inspect_page(db_path, client, trigger_dir):
    add_row(db_path, id=CID, name="web")
    response = client.get(f"/containers/{CID}/inspect")
    assert response.status_code == 200
    assert 'data-kind="inspect"' in response.text
    assert "Environment variable values that look secret" in response.text  # masking explained
    assert 'http-equiv="refresh"' not in response.text
    assert not logs_dir(trigger_dir).exists()  # the JavaScript sends the request, not the page
    assert client.get("/containers/nope/inspect").status_code == 404


def test_inspect_request_needs_header_and_known_container(db_path, client, trigger_dir):
    add_row(db_path, id=CID)
    assert client.post(f"/containers/{CID}/inspect").status_code == 403
    assert client.post("/containers/nope/inspect", headers=HEADERS).status_code == 404
    assert not logs_dir(trigger_dir).exists() or not any(logs_dir(trigger_dir).iterdir())


def test_inspect_full_flow(db_path, client, trigger_dir):
    add_row(db_path, id=CID)
    response = client.post(f"/containers/{CID}/inspect", headers=HEADERS)
    assert response.status_code == 202
    request_id = response.json()["request_id"]

    request_file = logs_dir(trigger_dir) / f"{request_id}.request"
    assert json.loads(request_file.read_text()) == {"container_id": CID, "kind": "inspect"}

    finish(trigger_dir, request_id, b'{\n  "Id": "abc"\n}')
    result = client.get(f"/logs/{request_id}")
    assert result.status_code == 200
    assert result.json() == {"Id": "abc"}
    assert list(logs_dir(trigger_dir).iterdir()) == []  # served once
    # A logs-style result without inspect details: nothing hidden, no button
    assert result.headers["X-Inspect-Masked"] == "0"
    assert result.headers["X-Inspect-Reveal-Allowed"] == "0"


def test_inspect_page_offers_hidden_reveal_button(db_path, client):
    add_row(db_path, id=CID, name="web")
    html = client.get(f"/containers/{CID}/inspect").text
    assert 'id="inspect-reveal" hidden' in html  # logs.js shows it only when allowed
    assert 'id="inspect-masked"' in html


def test_inspect_reveal_request(db_path, client, trigger_dir):
    add_row(db_path, id=CID)
    response = client.post(f"/containers/{CID}/inspect?reveal=true", headers=HEADERS)
    assert response.status_code == 202
    request_file = logs_dir(trigger_dir) / f"{response.json()['request_id']}.request"
    assert json.loads(request_file.read_text()) == {"container_id": CID, "kind": "inspect", "reveal": True}


@pytest.mark.parametrize(
    ("details", "headers"),
    [
        ({"masked": 3, "revealed": False, "reveal_allowed": False}, ("3", "0", "0")),
        ({"masked": 2, "revealed": False, "reveal_allowed": True}, ("2", "0", "1")),
        ({"masked": 0, "revealed": True, "reveal_allowed": True}, ("0", "1", "1")),
        # Unexpected values from the shared directory are not trusted
        ({"masked": "lots", "revealed": "yes", "reveal_allowed": 1}, ("0", "0", "0")),
        ({"masked": -1}, ("0", "0", "0")),
    ],
)
def test_inspect_masking_headers(db_path, client, trigger_dir, details, headers):
    add_row(db_path, id=CID)
    request_id = client.post(f"/containers/{CID}/inspect", headers=HEADERS).json()["request_id"]
    finish(trigger_dir, request_id, b"{}", {"status": "ok", "truncated": False, "bytes": 2, **details})

    result = client.get(f"/logs/{request_id}")

    assert (
        result.headers["X-Inspect-Masked"],
        result.headers["X-Inspect-Revealed"],
        result.headers["X-Inspect-Reveal-Allowed"],
    ) == headers
