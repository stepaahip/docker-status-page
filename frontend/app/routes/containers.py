"""Container table page (read-only)."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app import config, trigger
from app.db import fetch_containers
from app.templating import parse_time, templates

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def container_list(request: Request) -> HTMLResponse:
    containers = fetch_containers(config.get_db_path())

    # All rows of one collector pass share last_seen_at; the newest one is
    # the time of the last successful pass.
    last_update = None
    is_stale = True
    if containers:
        last_update = max(c["last_seen_at"] for c in containers)
        moment = parse_time(last_update)
        if moment is not None:
            age = (datetime.now(timezone.utc) - moment).total_seconds()
            is_stale = age > config.get_stale_after_seconds()

    running = sum(1 for c in containers or [] if c["status"] == "running")

    return templates.TemplateResponse(
        request,
        "containers.html",
        {
            "containers": containers,
            "running": running,
            "last_update": last_update,
            "is_stale": is_stale,
            "refresh_seconds": config.get_refresh_seconds(),
            "refresh_pending": trigger.is_pending(config.get_trigger_dir()),
        },
    )
