"""Label index: every label key with its values; links go to the filtered table."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.routes.common import group_labels, load_containers, page_context
from app.templating import templates

router = APIRouter(prefix="/labels")


@router.get("", response_class=HTMLResponse)
def label_list(request: Request) -> HTMLResponse:
    containers = load_containers()
    return templates.TemplateResponse(
        request,
        "labels.html",
        {**page_context(containers), "labels": group_labels(containers or [])},
    )
