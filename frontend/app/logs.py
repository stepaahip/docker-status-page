"""
Container logs and `docker inspect` on demand: requests to the collector and their results.

Protocol (shared with collector/app/logs.py), files in `<trigger dir>/logs/`:
- dashboard writes `<id>.request`, JSON {"container_id": "...", "lines": 100 | "all"}
  for logs, {"container_id": "...", "kind": "inspect"} for inspect data (with
  "reveal": true to ask for unmasked environment values) or
  {"network_id": "...", "kind": "network_inspect"} for a network's inspect data;
- collector writes `<id>.log` (text, only on success) and then `<id>.json`
  (status, truncated flag; for inspect: how many values were hidden and whether
  showing them is allowed), and deletes the request;
- dashboard serves the text once and deletes both files.

`<id>` is a random 128-bit token, so one browser tab cannot guess another
tab's result. Logs and inspect data are read fresh from Docker for every
request and are never stored in the database.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Union

LOGS_SUBDIR = "logs"
# Line counts offered on the page; "all" is capped by size in the collector
LINE_CHOICES = ("100", "500", "1000", "all")
# Protects the shared volume from filling up with unanswered requests
MAX_PENDING_REQUESTS = 5
# Same value as in the collector: older requests are dropped there
REQUEST_TTL_SECONDS = 120

REQUEST_ID_RE = re.compile(r"^[0-9a-f]{32}$")


@dataclass(frozen=True)
class LogResult:
    # "pending": the collector has not answered yet; "ok": log_path is ready;
    # "error": see message; "unknown": no such request (invalid, expired or
    # already served)
    state: str
    log_path: Optional[Path] = None
    truncated: bool = False
    message: str = ""
    # Container inspect only: secret-looking environment values hidden by the
    # collector, whether this result is unmasked, and whether the owner allows
    # unmasking (COLLECTOR_INSPECT_SHOW_SECRETS on the collector)
    masked: int = 0
    revealed: bool = False
    reveal_allowed: bool = False


def logs_dir(trigger_dir: Path) -> Path:
    return trigger_dir / LOGS_SUBDIR


def parse_lines(raw: str) -> Optional[Union[int, str]]:
    """'100' -> 100, 'all' -> 'all', anything else -> None."""
    if raw not in LINE_CHOICES:
        return None
    return raw if raw == "all" else int(raw)


def pending_count(directory: Path, now: Optional[float] = None) -> int:
    """Requests the collector has not picked up yet (stale ones are not counted)."""
    now = time.time() if now is None else now
    count = 0
    for path in directory.glob("*.request"):
        try:
            if now - path.stat().st_mtime < REQUEST_TTL_SECONDS:
                count += 1
        except FileNotFoundError:
            pass  # the collector just picked it up
    return count


def create_request(
    trigger_dir: Path,
    container_id: str,
    lines: Union[int, str, None],
    kind: str = "logs",
    reveal: bool = False,
) -> Optional[str]:
    """
    Write a request for the collector: logs (`lines`), inspect data
    (`kind="inspect"`) or a network's inspect data (`kind="network_inspect"`,
    `container_id` is then the network ID). `reveal` asks the collector for
    unmasked environment values in container inspect data; the collector
    refuses unless its owner allows it. Returns the id, or None if too many
    are pending.
    """
    directory = logs_dir(trigger_dir)
    directory.mkdir(parents=True, exist_ok=True)
    if pending_count(directory) >= MAX_PENDING_REQUESTS:
        return None
    request_id = secrets.token_hex(16)
    if kind == "network_inspect":
        data = json.dumps({"network_id": container_id, "kind": "network_inspect"})
    elif kind == "inspect":
        request: dict = {"container_id": container_id, "kind": "inspect"}
        if reveal:
            request["reveal"] = True
        data = json.dumps(request)
    else:
        data = json.dumps({"container_id": container_id, "lines": lines})
    # Write under a temporary name first: the collector only looks at
    # *.request files, so it never reads a half-written one
    tmp = directory / f"{request_id}.tmp"
    tmp.write_text(data, encoding="utf-8")
    os.replace(tmp, directory / f"{request_id}.request")
    return request_id


def get_result(trigger_dir: Path, request_id: str) -> LogResult:
    """State of one request. Unknown ids (and invalid ones) are 'unknown'."""
    if not REQUEST_ID_RE.match(request_id):
        return LogResult("unknown")
    directory = logs_dir(trigger_dir)
    result_path = directory / f"{request_id}.json"
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if (directory / f"{request_id}.request").exists():
            return LogResult("pending")
        return LogResult("unknown")
    except ValueError:
        return LogResult("error", message="Invalid result from the collector")

    if result.get("status") == "ok":
        masked = result.get("masked")
        return LogResult(
            "ok",
            directory / f"{request_id}.log",
            bool(result.get("truncated")),
            masked=masked if type(masked) is int and masked > 0 else 0,
            revealed=result.get("revealed") is True,
            reveal_allowed=result.get("reveal_allowed") is True,
        )
    return LogResult("error", message=str(result.get("message") or "Unknown error"))


def delete_result(trigger_dir: Path, request_id: str) -> None:
    """
    Delete a served result. Logs are shown once; a new request reads them
    fresh from Docker.
    """
    if not REQUEST_ID_RE.match(request_id):
        return
    directory = logs_dir(trigger_dir)
    for suffix in (".log", ".json"):
        (directory / f"{request_id}{suffix}").unlink(missing_ok=True)
