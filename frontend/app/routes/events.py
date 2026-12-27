"""Events page: what happened to containers (from the collector's Docker events stream)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app import config
from app.db import count_events, fetch_event_container_names, fetch_events
from app.events import ACTIONS, DEFAULT_PERIOD, EVENTS_PAGE_LIMIT, PERIOD_TITLES, PERIODS, since_nano
from app.routes.common import load_containers, page_context
from app.templating import templates

router = APIRouter(prefix="/events")


@router.get("", response_class=HTMLResponse)
def event_list(
    request: Request,
    container: Optional[str] = None,
    action: Optional[str] = None,
    period: str = DEFAULT_PERIOD,
) -> HTMLResponse:
    containers = load_containers()
    db_path = config.get_db_path()

    # Unknown values from a hand-edited URL fall back to defaults
    if period not in PERIODS:
        period = DEFAULT_PERIOD
    if action not in ACTIONS:
        action = None
    container = (container or "").strip() or None
    since = since_nano(period)

    events = fetch_events(
        db_path, container=container, action=action, since_nano=since, limit=EVENTS_PAGE_LIMIT
    )
    return templates.TemplateResponse(
        request,
        "events.html",
        {
            **page_context(containers),
            "events": events or [],
            "no_events_table": events is None,
            # Not "total": base.html uses that name for the number of containers
            "event_total": count_events(db_path, container=container, action=action, since_nano=since),
            "limit": EVENTS_PAGE_LIMIT,
            "container_names": fetch_event_container_names(db_path, since),
            # Link to the container page only while the container exists; a container the
            # collector has not seen yet (just created) is shown without a link
            "existing_ids": {c["id"] for c in containers or []},
            "removed_ids": {e["container_id"] for e in events or [] if e["action"] == "destroy"},
            "container": container,
            "action": action,
            "period": period,
            "actions": ACTIONS,
            "periods": PERIOD_TITLES,
        },
    )
