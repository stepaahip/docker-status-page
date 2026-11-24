"""Label index: every label key with its values; links go to the filtered table."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.routes.common import group_labels, load_containers, page_context, search_labels
from app.templating import templates

router = APIRouter(prefix="/labels")


@router.get("", response_class=HTMLResponse)
def label_list(request: Request, q: str = "") -> HTMLResponse:
    containers = load_containers()
    labels = group_labels(containers or [])
    query = q.strip()
    if query:
        labels = search_labels(labels, query)
    return templates.TemplateResponse(
        request,
        "labels.html",
        {**page_context(containers), "labels": labels, "query": query},
    )
