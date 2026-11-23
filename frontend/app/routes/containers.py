"""Container list (with optional label filter) and container detail pages."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.routes.common import filter_by_label, load_containers, page_context, parse_label_filter
from app.state import attention_reasons
from app.templating import templates

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def container_list(request: Request, label: Optional[str] = None) -> HTMLResponse:
    containers = load_containers()
    label_filter = parse_label_filter(label)

    shown = containers or []
    if label_filter is not None:
        shown = filter_by_label(shown, label_filter)

    # "Needs attention" block: always based on all containers, not the filter
    problems = [(c, attention_reasons(c)) for c in containers or []]
    problems = [(c, reasons) for c, reasons in problems if reasons]

    return templates.TemplateResponse(
        request,
        "containers.html",
        {
            **page_context(containers),
            "containers": shown,
            "label_filter": label_filter,
            "problems": problems,
        },
    )


@router.get("/containers/{container_id}", response_class=HTMLResponse)
def container_detail(request: Request, container_id: str) -> HTMLResponse:
    containers = load_containers()
    container = next((c for c in containers or [] if c["id"] == container_id), None)

    return templates.TemplateResponse(
        request,
        "container_detail.html",
        {**page_context(containers), "container": container, "container_id": container_id},
        # Removed containers disappear from the DB: answer 404, not an error
        status_code=200 if container or containers is None else 404,
    )
