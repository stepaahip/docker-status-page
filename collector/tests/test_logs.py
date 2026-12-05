"""Tests for on-demand container logs (request validation, size cap, results)."""

import json
import os
import time

import pytest
from docker.errors import APIError, NotFound

from app import logs

REQUEST_ID = "0123456789abcdef0123456789abcdef"
CONTAINER_ID = "a" * 64


def write_request(directory, data, request_id=REQUEST_ID):
    path = directory / f"{request_id}.request"
    path.write_text(json.dumps(data))
    return path


class FakeContainer:
    def __init__(self, chunks):
        self.chunks = chunks
        self.kwargs = None

    def logs(self, **kwargs):
        self.kwargs = kwargs
        return iter(self.chunks)


class FakeClient:
    def __init__(self, container=None, error=None, inspect=None):
        self.container = container
        self.error = error
        self.inspect = inspect
        self.containers = self  # client.containers.get(...)
        self.api = self  # client.api.inspect_container(...)

    def get(self, container_id):
        if self.error:
            raise self.error
        return self.container

    def inspect_container(self, container_id):
        if self.error:
            raise self.error
        return self.inspect

    def inspect_network(self, network_id):
        if self.error:
            raise self.error
        return self.inspect


def read_result(directory):
    return json.loads((directory / f"{REQUEST_ID}.json").read_text())


# --- parse_request ---------------------------------------------------------


@pytest.mark.parametrize("lines", [100, 500, 1000, "all"])
def test_valid_request(tmp_path, lines):
    path = write_request(tmp_path, {"container_id": CONTAINER_ID, "lines": lines})
    assert logs.parse_request(path) == logs.LogRequest(REQUEST_ID, CONTAINER_ID, lines)


@pytest.mark.parametrize(
    "data",
    [
        {"container_id": CONTAINER_ID, "lines": 50},  # not an allowed size
        {"container_id": CONTAINER_ID, "lines": "100"},  # string instead of int
        {"container_id": CONTAINER_ID, "lines": True},  # bool is an int in Python
        {"container_id": "../../etc", "lines": 100},  # not a container ID
        {"container_id": "web", "lines": 100},  # names are not accepted
        {"lines": 100},
        ["not", "a", "dict"],
    ],
)
def test_invalid_request_fields(tmp_path, data):
    assert logs.parse_request(write_request(tmp_path, data)) is None


def test_valid_inspect_request(tmp_path):
    path = write_request(tmp_path, {"container_id": CONTAINER_ID, "kind": "inspect"})
    assert logs.parse_request(path) == logs.LogRequest(REQUEST_ID, CONTAINER_ID, None, "inspect")


@pytest.mark.parametrize("kind", ["exec", "stop", "", None, 1])
def test_unknown_request_kind_is_rejected(tmp_path, kind):
    path = write_request(tmp_path, {"container_id": CONTAINER_ID, "lines": 100, "kind": kind})
    assert logs.parse_request(path) is None


@pytest.mark.parametrize(
    "data",
    [
        {"network_id": "b" * 64, "kind": "network_inspect"},
        {"network_id": "4zbz0kvyzd8b3c9k1o5j2hxqn", "kind": "network_inspect"},  # swarm network ID
    ],
)
def test_valid_network_inspect_request(tmp_path, data):
    path = write_request(tmp_path, data)
    expected = logs.LogRequest(REQUEST_ID, data["network_id"], None, "network_inspect")
    assert logs.parse_request(path) == expected


@pytest.mark.parametrize(
    "data",
    [
        {"network_id": "bridge", "kind": "network_inspect"},  # names are not accepted
        {"network_id": "../../etc/passwd", "kind": "network_inspect"},
        {"container_id": "b" * 64, "kind": "network_inspect"},  # wrong field
    ],
)
def test_invalid_network_inspect_request(tmp_path, data):
    assert logs.parse_request(write_request(tmp_path, data)) is None


def test_handle_network_inspect_request(tmp_path):
    inspect = {"Name": "bridge", "IPAM": {"Config": [{"Subnet": "172.17.0.0/16"}]}}
    path = write_request(tmp_path, {"network_id": "b" * 64, "kind": "network_inspect"})
    logs.handle_request(FakeClient(inspect=inspect), tmp_path, path, max_bytes=1024)
    assert json.loads((tmp_path / f"{REQUEST_ID}.log").read_text()) == inspect
    assert read_result(tmp_path)["status"] == "ok"


def test_handle_network_inspect_not_found(tmp_path):
    path = write_request(tmp_path, {"network_id": "b" * 64, "kind": "network_inspect"})
    logs.handle_request(FakeClient(error=NotFound("gone")), tmp_path, path, 1024)
    assert read_result(tmp_path)["message"] == "Network not found (removed?)"


def test_invalid_request_id_and_json(tmp_path):
    assert (
        logs.parse_request(
            write_request(tmp_path, {"container_id": CONTAINER_ID, "lines": 100}, request_id="not-hex")
        )
        is None
    )
    path = tmp_path / f"{REQUEST_ID}.request"
    path.write_text("{broken")
    assert logs.parse_request(path) is None


# --- keep_tail -------------------------------------------------------------


def test_keep_tail_small_stream_is_unchanged():
    assert logs.keep_tail([b"a\n", b"b\n"], 100) == (b"a\nb\n", False)


def test_keep_tail_keeps_newest_full_lines():
    chunks = [f"line {i}\n".encode() for i in range(100)]
    data, truncated = logs.keep_tail(chunks, 30)
    assert truncated is True
    assert len(data) <= 30
    assert data.endswith(b"line 99\n")
    assert data.startswith(b"line ")  # cut at a line start, not mid-line


# --- handle_request --------------------------------------------------------


def test_handle_request_writes_log_and_result(tmp_path):
    container = FakeContainer([b"2026-11-23T10:00:00Z hello\n"])
    path = write_request(tmp_path, {"container_id": CONTAINER_ID, "lines": "all"})

    logs.handle_request(FakeClient(container), tmp_path, path, max_bytes=1024)

    assert (tmp_path / f"{REQUEST_ID}.log").read_bytes() == b"2026-11-23T10:00:00Z hello\n"
    assert read_result(tmp_path) == {"status": "ok", "truncated": False, "bytes": 27}
    assert not path.exists()
    assert container.kwargs["tail"] == "all"
    assert container.kwargs["timestamps"] is True
    assert container.kwargs["follow"] is False


def test_handle_inspect_request_writes_pretty_json(tmp_path):
    inspect = {"Id": CONTAINER_ID, "Config": {"Env": ["A=1"]}}
    path = write_request(tmp_path, {"container_id": CONTAINER_ID, "kind": "inspect"})

    logs.handle_request(FakeClient(inspect=inspect), tmp_path, path, max_bytes=1024)

    text = (tmp_path / f"{REQUEST_ID}.log").read_text()
    assert json.loads(text) == inspect
    assert "\n  " in text  # indented for reading
    assert read_result(tmp_path) == {
        "status": "ok",
        "truncated": False,
        "bytes": len(text),
        "masked": 0,
        "revealed": False,
        "reveal_allowed": False,
    }
    assert not path.exists()


INSPECT_WITH_SECRETS = {
    "Id": CONTAINER_ID,
    "Config": {"Env": ["TZ=UTC", "DB_PASSWORD=hunter2", "DATABASE_URL=postgres://app:pw@db/app"]},
}


def test_inspect_hides_secret_environment_values(tmp_path):
    path = write_request(tmp_path, {"container_id": CONTAINER_ID, "kind": "inspect"})

    logs.handle_request(FakeClient(inspect=INSPECT_WITH_SECRETS), tmp_path, path, max_bytes=1024)

    text = (tmp_path / f"{REQUEST_ID}.log").read_text()
    assert json.loads(text)["Config"]["Env"] == [
        "TZ=UTC",
        "DB_PASSWORD=***",
        "DATABASE_URL=postgres://***@db/app",
    ]
    assert "hunter2" not in text and ":pw@" not in text
    result = read_result(tmp_path)
    assert result["masked"] == 2
    assert result["revealed"] is False
    assert result["reveal_allowed"] is False


def test_inspect_masks_even_when_reveal_is_allowed_but_not_asked(tmp_path):
    path = write_request(tmp_path, {"container_id": CONTAINER_ID, "kind": "inspect"})
    logs.handle_request(FakeClient(inspect=INSPECT_WITH_SECRETS), tmp_path, path, 1024, show_secrets=True)
    assert "hunter2" not in (tmp_path / f"{REQUEST_ID}.log").read_text()
    assert read_result(tmp_path)["reveal_allowed"] is True


def test_inspect_reveal_when_allowed(tmp_path):
    path = write_request(tmp_path, {"container_id": CONTAINER_ID, "kind": "inspect", "reveal": True})

    logs.handle_request(FakeClient(inspect=INSPECT_WITH_SECRETS), tmp_path, path, 1024, show_secrets=True)

    assert json.loads((tmp_path / f"{REQUEST_ID}.log").read_text()) == INSPECT_WITH_SECRETS
    result = read_result(tmp_path)
    assert result["masked"] == 0
    assert result["revealed"] is True


def test_inspect_reveal_refused_when_not_allowed(tmp_path):
    path = write_request(tmp_path, {"container_id": CONTAINER_ID, "kind": "inspect", "reveal": True})

    logs.handle_request(FakeClient(inspect=INSPECT_WITH_SECRETS), tmp_path, path, 1024, show_secrets=False)

    assert not (tmp_path / f"{REQUEST_ID}.log").exists()
    result = read_result(tmp_path)
    assert result["status"] == "error"
    assert "COLLECTOR_INSPECT_SHOW_SECRETS" in result["message"]
    assert not path.exists()


@pytest.mark.parametrize("reveal", ["true", 1, None, []])
def test_inspect_reveal_must_be_a_boolean(tmp_path, reveal):
    path = write_request(tmp_path, {"container_id": CONTAINER_ID, "kind": "inspect", "reveal": reveal})
    assert logs.parse_request(path) is None


def test_inspect_request_without_reveal_defaults_to_false(tmp_path):
    path = write_request(tmp_path, {"container_id": CONTAINER_ID, "kind": "inspect"})
    assert logs.parse_request(path).reveal is False


def test_handle_inspect_request_api_error(tmp_path):
    path = write_request(tmp_path, {"container_id": CONTAINER_ID, "kind": "inspect"})
    logs.handle_request(FakeClient(error=APIError("500", explanation="boom")), tmp_path, path, 1024)
    assert read_result(tmp_path)["message"] == "Docker could not return inspect data: boom"


def test_handle_request_container_not_found(tmp_path):
    path = write_request(tmp_path, {"container_id": CONTAINER_ID, "lines": 100})
    logs.handle_request(FakeClient(error=NotFound("gone")), tmp_path, path, 1024)

    assert read_result(tmp_path)["status"] == "error"
    assert not (tmp_path / f"{REQUEST_ID}.log").exists()
    assert not path.exists()


def test_handle_request_docker_api_error(tmp_path):
    path = write_request(tmp_path, {"container_id": CONTAINER_ID, "lines": 100})
    error = APIError("500", explanation="configured logging driver does not support reading")
    logs.handle_request(FakeClient(error=error), tmp_path, path, 1024)

    assert "logging driver" in read_result(tmp_path)["message"]


def test_handle_request_connection_error_is_reported_and_raised(tmp_path):
    path = write_request(tmp_path, {"container_id": CONTAINER_ID, "lines": 100})
    with pytest.raises(ConnectionError):
        logs.handle_request(FakeClient(error=ConnectionError()), tmp_path, path, 1024)
    assert read_result(tmp_path)["status"] == "error"
    assert not path.exists()


def test_handle_invalid_request_is_deleted_without_result(tmp_path):
    path = write_request(tmp_path, {"container_id": "bad", "lines": 100})
    logs.handle_request(FakeClient(), tmp_path, path, 1024)
    assert list(tmp_path.iterdir()) == []


# --- cleanup ---------------------------------------------------------------


def test_cleanup_removes_only_old_files(tmp_path):
    fresh = tmp_path / "fresh.log"
    old_result = tmp_path / "old.log"
    old_request = tmp_path / "old.request"
    for p in (fresh, old_result, old_request):
        p.write_text("x")
    now = time.time()
    os.utime(old_result, (now - logs.RESULT_TTL_SECONDS - 1,) * 2)
    os.utime(old_request, (now - logs.REQUEST_TTL_SECONDS - 1,) * 2)

    assert logs.cleanup(tmp_path, now) == 2
    assert [p.name for p in tmp_path.iterdir()] == ["fresh.log"]
