"""Network list and per-network container pages."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.routes.common import group_networks, load_containers, page_context, search_networks
from app.templating import templates

router = APIRouter(prefix="/networks")


@router.get("", response_class=HTMLResponse)
def network_list(request: Request, q: str = "") -> HTMLResponse:
    containers = load_containers()
    networks = group_networks(containers or [])
    query = q.strip()
    if query:
        networks = search_networks(networks, query)
    return templates.TemplateResponse(
        request,
        "networks.html",
        {**page_context(containers), "networks": networks, "query": query},
    )


@router.get("/{name}", response_class=HTMLResponse)
def network_detail(request: Request, name: str) -> HTMLResponse:
    containers = load_containers()
    members = [c for c in containers or [] if name in c["networks"]]
    return templates.TemplateResponse(
        request,
        "network.html",
        {**page_context(containers), "network": name, "containers": members},
        status_code=200 if members or containers is None else 404,
    )
