"""About page: what the dashboard is, its version, documentation links and license."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.routes.common import load_containers, page_context
from app.templating import templates

router = APIRouter(prefix="/about")


@router.get("", response_class=HTMLResponse)
def about(request: Request) -> HTMLResponse:
    # The header still shows the container summary; the page itself needs no data
    return templates.TemplateResponse(request, "about.html", page_context(load_containers()))
