"""Docker Compose project list and project detail pages (read-only)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app import config
from app.compose import (
    PROJECT_FILTERS,
    filter_projects,
    find_project,
    group_projects,
    matches_project,
    project_counts,
    standalone_count,
)
from app.db import fetch_volumes
from app.routes.common import load_containers, page_context
from app.templating import templates

router = APIRouter(prefix="/compose")


def _load_projects(containers: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    # Volumes are optional (None before the collector created the table):
    # they only add "down" projects and volume names
    return group_projects(containers or [], fetch_volumes(config.get_db_path()))


@router.get("", response_class=HTMLResponse)
def project_list(request: Request, q: Optional[str] = None, state: str = "all") -> HTMLResponse:
    containers = load_containers()
    projects = _load_projects(containers)

    if state not in PROJECT_FILTERS:
        state = "all"
    query = (q or "").strip()
    shown = [p for p in projects if matches_project(p, query)] if query else projects
    counts = project_counts(shown)
    shown = filter_projects(shown, state)

    return templates.TemplateResponse(
        request,
        "compose.html",
        {
            **page_context(containers),
            "projects": shown,
            "project_total": len(projects),
            "standalone": standalone_count(containers or []),
            "counts": counts,
            "query": query,
            "state": state,
        },
    )


@router.get("/{name}", response_class=HTMLResponse)
def project_detail(request: Request, name: str) -> HTMLResponse:
    containers = load_containers()
    project = find_project(_load_projects(containers), name)
    return templates.TemplateResponse(
        request,
        "compose_project.html",
        {
            **page_context(containers),
            "project": project,
            "project_name": name,
            # used by the shared container table
            "containers": project["containers"] if project else [],
        },
        status_code=200 if project or containers is None else 404,
    )
