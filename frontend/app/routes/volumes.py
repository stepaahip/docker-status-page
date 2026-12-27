"""Volume list and volume detail pages (read-only)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app import config
from app.db import fetch_volumes
from app.inventory import (
    PRUNE_ANONYMOUS_VOLUMES,
    PRUNE_UNUSED_VOLUMES,
    VOLUME_FILTERS,
    VOLUME_SORT_KEYS,
    VOLUMES_DESCENDING_BY_DEFAULT,
    attach_volume_usage,
    filter_volumes,
    find_volume,
    matches_volume,
    sizes_measured_at,
    sort_volumes,
    total_volume_size,
    volume_counts,
)
from app.routes.common import load_containers, page_context
from app.templating import templates

router = APIRouter(prefix="/volumes")


def _load_volumes(containers: Optional[List[Dict[str, Any]]]) -> Optional[List[Dict[str, Any]]]:
    """Volumes joined with containers; None if the collector has no volume data yet."""
    volumes = fetch_volumes(config.get_db_path())
    if volumes is None:
        return None
    return attach_volume_usage(volumes, containers or [])


@router.get("", response_class=HTMLResponse)
def volume_list(
    request: Request,
    q: Optional[str] = None,
    state: str = "all",
    sort: str = "name",
    order: Optional[str] = None,
) -> HTMLResponse:
    containers = load_containers()
    volumes = _load_volumes(containers)
    all_volumes = volumes or []

    if state not in VOLUME_FILTERS:
        state = "all"
    if sort not in VOLUME_SORT_KEYS:
        sort = "name"
    if order not in ("asc", "desc"):
        order = "desc" if sort in VOLUMES_DESCENDING_BY_DEFAULT else "asc"
    query = (q or "").strip()

    shown = [v for v in all_volumes if matches_volume(v, query)] if query else all_volumes
    counts = volume_counts(shown)
    shown = sort_volumes(filter_volumes(shown, state), sort, descending=(order == "desc"))

    return templates.TemplateResponse(
        request,
        "volumes.html",
        {
            **page_context(containers),
            "volumes": shown,
            "no_volumes": volumes is None,
            "volume_total": len(all_volumes),
            "unused_total": len(filter_volumes(all_volumes, "unused")),
            "volume_size": total_volume_size(all_volumes),
            "unused_size": total_volume_size(filter_volumes(all_volumes, "unused")),
            "measured_at": sizes_measured_at(all_volumes),
            "counts": counts,
            "query": query,
            "state": state,
            "sort": sort,
            "order": order,
            "prune_unused": PRUNE_UNUSED_VOLUMES,
            "prune_anonymous": PRUNE_ANONYMOUS_VOLUMES,
        },
    )


@router.get("/{name}", response_class=HTMLResponse)
def volume_detail(request: Request, name: str) -> HTMLResponse:
    containers = load_containers()
    volume = find_volume(_load_volumes(containers) or [], name)
    return templates.TemplateResponse(
        request,
        "volume.html",
        {**page_context(containers), "volume": volume, "volume_name": name},
        status_code=200 if volume or containers is None else 404,
    )
