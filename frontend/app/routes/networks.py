"""Network list, network detail and network inspect pages (read-only)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from fastapi import APIRouter, Header, HTTPException, Request, status
from fastapi.responses import HTMLResponse

from app import config
from app import logs as log_requests
from app.db import fetch_networks
from app.networks import (
    NETWORK_FILTERS,
    NETWORK_SORT_KEYS,
    NETWORKS_DESCENDING_BY_DEFAULT,
    PRUNE_NETWORKS,
    attach_network_usage,
    filter_networks,
    find_network,
    matches_network,
    network_counts,
    sort_networks,
)
from app.routes.common import load_containers, page_context
from app.routes.refresh import REQUIRED_HEADER_VALUE
from app.templating import templates

router = APIRouter(prefix="/networks")


def _load_networks(containers: Optional[List[Dict[str, Any]]]) -> Tuple[List[Dict[str, Any]], bool]:
    """
    Networks joined with containers. Before the collector has network data
    (older collector), the list is built from the container rows only.
    """
    networks = fetch_networks(config.get_db_path())
    return attach_network_usage(networks or [], containers or []), networks is None


@router.get("", response_class=HTMLResponse)
def network_list(
    request: Request,
    q: Optional[str] = None,
    state: str = "all",
    sort: str = "name",
    order: Optional[str] = None,
) -> HTMLResponse:
    containers = load_containers()
    all_networks, no_details = _load_networks(containers)

    if state not in NETWORK_FILTERS:
        state = "all"
    if sort not in NETWORK_SORT_KEYS:
        sort = "name"
    if order not in ("asc", "desc"):
        order = "desc" if sort in NETWORKS_DESCENDING_BY_DEFAULT else "asc"
    query = (q or "").strip()

    shown = [n for n in all_networks if matches_network(n, query)] if query else all_networks
    counts = network_counts(shown)
    shown = sort_networks(filter_networks(shown, state), sort, descending=(order == "desc"))

    return templates.TemplateResponse(
        request,
        "networks.html",
        {
            **page_context(containers),
            "networks": shown,
            "no_details": no_details,
            "network_total": len(all_networks),
            "unused_total": len(filter_networks(all_networks, "unused")),
            "counts": counts,
            "query": query,
            "state": state,
            "sort": sort,
            "order": order,
            "prune_networks": PRUNE_NETWORKS,
        },
    )


@router.get("/{name}", response_class=HTMLResponse)
def network_detail(request: Request, name: str) -> HTMLResponse:
    containers = load_containers()
    networks, _ = _load_networks(containers)
    network = find_network(networks, name)
    return templates.TemplateResponse(
        request,
        "network.html",
        {**page_context(containers), "network": network, "network_name": name},
        status_code=200 if network or containers is None else 404,
    )


def _find_network_id(name: str) -> str:
    """ID of a network known to the collector; 404 for unknown names and placeholders."""
    network = find_network(fetch_networks(config.get_db_path()) or [], name)
    if network is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Network not found")
    return network["id"]


@router.get("/{name}/inspect", response_class=HTMLResponse)
def network_inspect_page(request: Request, name: str) -> HTMLResponse:
    """Full `docker network inspect` JSON, loaded by static/js/logs.js."""
    containers = load_containers()
    network = find_network(fetch_networks(config.get_db_path()) or [], name)
    context = {
        **page_context(containers),
        "refresh_seconds": None,  # reloading would ask the collector again
        "found": network is not None,
        "missing_text": f"Network {name} was not found. It may have been removed.",
        "section": ("Networks", "/networks"),
        "object_name": name,
        "object_href": f"/networks/{quote(name)}",
        "request_url": f"/networks/{quote(name)}/inspect",
        "hint": "",
        "can_reveal": False,  # networks have no environment variables
    }
    return templates.TemplateResponse(
        request,
        "inspect.html",
        context,
        status_code=200 if network or containers is None else 404,
    )


@router.post("/{name}/inspect", status_code=status.HTTP_202_ACCEPTED)
def request_network_inspect(name: str, x_requested_by: str | None = Header(default=None)) -> dict:
    # Same protection as the logs and Refresh buttons
    if x_requested_by != REQUIRED_HEADER_VALUE:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Missing header")
    network_id = _find_network_id(name)
    request_id = log_requests.create_request(
        config.get_trigger_dir(), network_id, None, kind="network_inspect"
    )
    if request_id is None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests are waiting, try again shortly",
        )
    return {"request_id": request_id}
