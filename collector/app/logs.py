"""
Container logs and `docker inspect` output on demand, requested from the dashboard.

The dashboard has no Docker access, so it asks the collector through files
in `<trigger dir>/logs/` (same idea as the Refresh button):

1. dashboard writes `<id>.request`, JSON:
   - logs:    {"container_id": "...", "lines": 100 | "all"}
   - inspect: {"container_id": "...", "kind": "inspect"}, optionally "reveal": true
     to skip hiding secret-looking environment values (only if the owner
     allows it with COLLECTOR_INSPECT_SHOW_SECRETS)
   - network inspect: {"network_id": "...", "kind": "network_inspect"}
2. collector reads the logs (or the inspect data) and writes `<id>.log`
   (the text, only on success), then `<id>.json` (the result: ok/error,
   truncated flag; for inspect also how many values were hidden) and deletes
   the request. The JSON is written last, so
   its presence means "done".
3. dashboard serves the text once and deletes both files.

`<id>` is a random token chosen by the dashboard. Nothing is stored in the
database, and log contents and inspect data are never written to the
collector's own log: they may contain secrets (inspect includes environment
variables; secret-looking values are hidden here, see app/masking.py).
Results nobody picked up are deleted after RESULT_TTL_SECONDS.

The request comes from the less trusted side (the web-facing dashboard),
so every field is validated here: the only thing a request can make the
collector do is read the logs or the inspect data of one container, or the
inspect data of one network.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional, Union

from docker import DockerClient
from docker.errors import APIError, NotFound

from app.docker_client import get_client
from app.masking import mask_container_inspect

logger = logging.getLogger(__name__)

LOGS_SUBDIR = "logs"
# How often the logs thread looks for new request files
POLL_SECONDS = 0.5
# Results the dashboard did not pick up (tab closed) are removed after this
RESULT_TTL_SECONDS = 300
# Requests older than this are dropped (e.g. queued while the collector was down)
REQUEST_TTL_SECONDS = 120

ALLOWED_LINES = {100, 500, 1000}  # or "all"
# What a request can ask for; requests without "kind" are logs requests
KINDS = ("logs", "inspect", "network_inspect")
# 32 hex characters = the dashboard's secrets.token_hex(16)
REQUEST_ID_RE = re.compile(r"^[0-9a-f]{32}$")
# Short (12) or full (64) hex container ID: no names, paths or other input
CONTAINER_ID_RE = re.compile(r"^[0-9a-f]{12,64}$")
# Network IDs: 64 hex characters on a single host; swarm networks use 25
# lowercase letters and digits. Again no names.
NETWORK_ID_RE = re.compile(r"^[0-9a-z]{12,64}$")


@dataclass(frozen=True)
class LogRequest:
    request_id: str
    container_id: str  # for "network_inspect": the network ID
    lines: Union[int, str, None]  # 100 / 500 / 1000 or "all"; None for inspect
    kind: str = "logs"  # "logs", "inspect" or "network_inspect"
    reveal: bool = False  # inspect: show environment values unmasked (if allowed)


def logs_dir(trigger_dir: Path) -> Path:
    return trigger_dir / LOGS_SUBDIR


def parse_request(path: Path) -> Optional[LogRequest]:
    """Read and validate one request file; None if it is invalid."""
    request_id = path.name.removesuffix(".request")
    if not REQUEST_ID_RE.match(request_id):
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    if not isinstance(data, dict):
        return None
    kind = data.get("kind", "logs")
    if kind not in KINDS:
        return None
    if kind == "network_inspect":
        network_id = data.get("network_id")
        if not isinstance(network_id, str) or not NETWORK_ID_RE.match(network_id):
            return None
        return LogRequest(request_id, network_id, None, kind)
    container_id = data.get("container_id")
    lines = data.get("lines")
    if not isinstance(container_id, str) or not CONTAINER_ID_RE.match(container_id):
        return None
    if kind == "inspect":
        reveal = data.get("reveal", False)
        if not isinstance(reveal, bool):
            return None
        return LogRequest(request_id, container_id, None, kind, reveal)
    # bool is a subclass of int in Python, so exclude it explicitly
    if not (lines == "all" or (type(lines) is int and lines in ALLOWED_LINES)):
        return None
    return LogRequest(request_id, container_id, lines)


def keep_tail(chunks: Iterable[bytes], max_bytes: int) -> tuple[bytes, bool]:
    """
    Read a stream of chunks and keep only the last `max_bytes`.
    Returns (data, truncated). Memory use stays around `max_bytes`.
    """
    kept: deque[bytes] = deque()
    size = 0
    truncated = False
    for chunk in chunks:
        kept.append(chunk)
        size += len(chunk)
        # Drop whole chunks from the start while the rest is still big enough
        while kept and size - len(kept[0]) >= max_bytes:
            size -= len(kept.popleft())
            truncated = True
    data = b"".join(kept)
    if len(data) > max_bytes:
        data = data[-max_bytes:]
        truncated = True
    if truncated:
        # Start at a full line, not in the middle of one
        newline = data.find(b"\n")
        if newline != -1:
            data = data[newline + 1 :]
    return data, truncated


def read_logs(client: DockerClient, request: LogRequest, max_bytes: int) -> tuple[bytes, bool]:
    """Fetch stdout + stderr with timestamps, capped to the last `max_bytes`."""
    container = client.containers.get(request.container_id)
    stream = container.logs(
        stdout=True,
        stderr=True,
        timestamps=True,
        tail=request.lines,  # an int or "all"
        stream=True,
        follow=False,
    )
    return keep_tail(stream, max_bytes)


def read_inspect(client: DockerClient, request: LogRequest, show_secrets: bool) -> tuple[bytes, dict]:
    """
    Full `docker inspect` of one container (or network) as pretty-printed JSON,
    plus details for the result. Secret-looking environment values of a
    container are hidden unless the request asks to reveal them and the owner
    allows it (`show_secrets`).
    """
    if request.kind == "network_inspect":
        data = client.api.inspect_network(request.container_id)
        return json.dumps(data, indent=2).encode(), {}
    data = client.api.inspect_container(request.container_id)
    revealed = request.reveal and show_secrets
    masked = 0
    if not revealed:
        data, masked = mask_container_inspect(data)
    details = {"masked": masked, "revealed": revealed, "reveal_allowed": show_secrets}
    return json.dumps(data, indent=2).encode(), details


def _write_atomic(path: Path, data: bytes) -> None:
    """Write to a temporary name first so readers never see a partial file."""
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def write_result(directory: Path, request_id: str, result: dict, text: bytes = b"") -> None:
    """Write the log text (only for an "ok" result) and then the result JSON."""
    if result.get("status") == "ok":
        _write_atomic(directory / f"{request_id}.log", text)
    # Written last: tells the dashboard the result is complete
    _write_atomic(directory / f"{request_id}.json", json.dumps(result).encode())


def handle_request(
    client: DockerClient, directory: Path, path: Path, max_bytes: int, show_secrets: bool = False
) -> None:
    """
    Serve one request file and delete it. Docker errors become an error
    result for the dashboard; connection errors are also re-raised so that
    serve_forever() reconnects.
    """
    request = parse_request(path)
    try:
        if request is None:
            logger.warning("Ignoring invalid logs request %s", path.name)
            return
        what = "logs" if request.kind == "logs" else "inspect data"
        if request.reveal and not show_secrets:
            write_result(
                directory,
                request.request_id,
                {
                    "status": "error",
                    "message": "Showing secret values is turned off (COLLECTOR_INSPECT_SHOW_SECRETS)",
                },
            )
            return
        details: dict = {}
        try:
            if request.kind != "logs":
                data, details = read_inspect(client, request, show_secrets)
                truncated = False
            else:
                data, truncated = read_logs(client, request, max_bytes)
        except NotFound:
            write_result(
                directory,
                request.request_id,
                {
                    "status": "error",
                    "message": f"{'Network' if request.kind == 'network_inspect' else 'Container'} "
                    "not found (removed?)",
                },
            )
            return
        except APIError as exc:
            # Docker answered with an error, e.g. a logging driver that cannot be read
            write_result(
                directory,
                request.request_id,
                {"status": "error", "message": f"Docker could not return {what}: {exc.explanation}"},
            )
            return
        except Exception:
            # Anything else is most likely a connection problem: report it
            # and let the caller reconnect
            write_result(
                directory,
                request.request_id,
                {"status": "error", "message": "Docker is unavailable, try again later"},
            )
            raise
        write_result(
            directory,
            request.request_id,
            {"status": "ok", "truncated": truncated, "bytes": len(data), **details},
            data,
        )
        # Only metadata is logged, never the log contents or inspect data
        if request.kind == "network_inspect":
            logger.info("Served network inspect: network=%s bytes=%d", request.container_id[:12], len(data))
        elif request.kind == "inspect":
            logger.info(
                "Served inspect: container=%s bytes=%d masked=%d revealed=%s",
                request.container_id[:12],
                len(data),
                details.get("masked", 0),
                details.get("revealed", False),
            )
        else:
            logger.info(
                "Served logs: container=%s lines=%s bytes=%d truncated=%s",
                request.container_id[:12],
                request.lines,
                len(data),
                truncated,
            )
    finally:
        path.unlink(missing_ok=True)


def cleanup(directory: Path, now: Optional[float] = None) -> int:
    """Delete stale requests and results nobody picked up. Returns the count."""
    now = time.time() if now is None else now
    removed = 0
    for path in directory.iterdir():
        ttl = REQUEST_TTL_SECONDS if path.suffix == ".request" else RESULT_TTL_SECONDS
        try:
            if now - path.stat().st_mtime > ttl:
                path.unlink()
                removed += 1
        except FileNotFoundError:
            pass  # the dashboard deleted it in the meantime
    return removed


def serve_forever(
    stop: threading.Event,
    trigger_dir: Path,
    max_bytes: Callable[[], int],
    show_secrets: bool = False,
) -> None:
    """
    Background thread: answer logs and inspect requests until `stop` is set.
    Runs separately from collection passes, so logs open quickly even
    during a long pass. Uses its own Docker client and reconnects after errors.
    `max_bytes` is asked for every request: the cap can be changed on the
    Settings page while the collector runs.
    """
    directory = logs_dir(trigger_dir)
    directory.mkdir(parents=True, exist_ok=True)
    client: Optional[DockerClient] = None
    last_cleanup = 0.0
    while not stop.is_set():
        try:
            requests = sorted(directory.glob("*.request"), key=lambda p: p.stat().st_mtime)
        except OSError:
            # A request file disappeared between glob() and stat(): try again later
            requests = []
        for path in requests:
            if stop.is_set():
                break
            try:
                if client is None:
                    client = get_client()
                handle_request(client, directory, path, max_bytes(), show_secrets)
            except Exception:
                logger.warning("Logs request failed; reconnecting to Docker", exc_info=True)
                if client is not None:
                    client.close()
                client = None
        # Stale files do not need to be removed quickly: check every 30 s
        if time.monotonic() - last_cleanup > 30:
            cleanup(directory)
            last_cleanup = time.monotonic()
        stop.wait(POLL_SECONDS)
    if client is not None:
        client.close()
