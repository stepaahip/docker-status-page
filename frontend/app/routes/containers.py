"""Container list (search, filters, sorting) and container detail pages."""

from __future__ import annotations

import time
from typing import Optional

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app import config
from app.db import fetch_events, fetch_networks
from app.events import RECENT_EVENTS_LIMIT
from app.history import load_history
from app.networks import container_addresses
from app.routes.common import (
    SORT_KEYS,
    STATE_FILTERS,
    filter_by_label,
    filter_by_state,
    load_containers,
    matches_query,
    page_context,
    parse_label_filter,
    sort_containers,
    state_counts,
)
from app.state import attention_reasons
from app.templating import templates

router = APIRouter()

# Columns where the biggest value is the most interesting one
DESCENDING_BY_DEFAULT = {"cpu", "memory", "disk", "started"}


@router.get("/", response_class=HTMLResponse)
def container_list(
    request: Request,
    q: Optional[str] = None,
    state: str = "all",
    label: Optional[str] = None,
    network: Optional[str] = None,
    sort: str = "name",
    order: Optional[str] = None,
) -> HTMLResponse:
    containers = load_containers()
    all_containers = containers or []

    # Unknown values from a hand-edited URL fall back to defaults
    if state not in STATE_FILTERS:
        state = "all"
    if sort not in SORT_KEYS:
        sort = "name"
    if order not in ("asc", "desc"):
        order = "desc" if sort in DESCENDING_BY_DEFAULT else "asc"
    query = (q or "").strip()
    label_filter = parse_label_filter(label)
    network = (network or "").strip() or None

    # Search, label and network filters first; the state chips then show
    # counts within that result.
    shown = all_containers
    if query:
        shown = [c for c in shown if matches_query(c, query)]
    if label_filter is not None:
        shown = filter_by_label(shown, label_filter)
    if network:
        shown = [c for c in shown if network in c["networks"]]
    counts = state_counts(shown)
    shown = filter_by_state(shown, state)
    shown = sort_containers(shown, sort, descending=(order == "desc"))

    # "Needs attention" block: always based on all containers, not the filter
    problems = [(c, attention_reasons(c)) for c in all_containers]
    problems = [(c, reasons) for c, reasons in problems if reasons]

    return templates.TemplateResponse(
        request,
        "containers.html",
        {
            **page_context(containers),
            "containers": shown,
            "problems": problems,
            "query": query,
            "state": state,
            "counts": counts,
            "label_filter": label_filter,
            "label_raw": label or "",
            "network": network,
            "sort": sort,
            "order": order,
            "filtered": bool(query or label_filter or network or state != "all"),
        },
    )


@router.get("/containers/{container_id}", response_class=HTMLResponse)
def container_detail(request: Request, container_id: str, period: Optional[str] = None) -> HTMLResponse:
    containers = load_containers()
    container = next((c for c in containers or [] if c["id"] == container_id), None)

    # IP addresses per network (only running containers have them)
    addresses = container_addresses(fetch_networks(config.get_db_path()), container) if container else {}
    recent_events = (
        fetch_events(config.get_db_path(), container_id=container_id, limit=RECENT_EVENTS_LIMIT) or []
        if container
        else []
    )
    # `period` = minutes shown in the charts
    now_ms = int(time.time() * 1000)
    history = load_history(config.get_db_path(), container, period, now_ms) if container else None

    return templates.TemplateResponse(
        request,
        "container_detail.html",
        {
            **page_context(containers),
            "container": container,
            "container_id": container_id,
            "addresses": addresses,
            "recent_events": recent_events,
            "history": history,
        },
        # Removed containers disappear from the DB: answer 404, not an error
        status_code=200 if container or containers is None else 404,
    )
