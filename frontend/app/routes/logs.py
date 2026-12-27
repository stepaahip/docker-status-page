"""
Container logs and inspect pages. Both are loaded only when the user opens
them: the page asks the collector (via files, see app/logs.py) and shows the
text. These endpoints never talk to Docker themselves.
"""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Header, HTTPException, Request, Response, status
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.background import BackgroundTask

from app import config
from app import logs as log_requests
from app.routes.common import load_containers, page_context
from app.routes.refresh import REQUIRED_HEADER_VALUE
from app.templating import templates

router = APIRouter()


def _find_container(container_id: str) -> dict:
    containers = load_containers() or []
    container = next((c for c in containers if c["id"] == container_id), None)
    if container is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Container not found")
    return container


@router.get("/containers/{container_id}/logs", response_class=HTMLResponse)
def logs_page(request: Request, container_id: str, lines: str = "") -> HTMLResponse:
    containers = load_containers()
    container = next((c for c in containers or [] if c["id"] == container_id), None)
    context = {
        **page_context(containers),
        # No auto-refresh here: reloading would fetch the logs again
        "refresh_seconds": None,
        "container": container,
        "container_id": container_id,
        "choices": log_requests.LINE_CHOICES,
        # Loaded automatically only when the link already named a size
        "initial_lines": lines if lines in log_requests.LINE_CHOICES else "",
    }
    return templates.TemplateResponse(
        request,
        "logs.html",
        context,
        status_code=200 if container or containers is None else 404,
    )


@router.get("/containers/{container_id}/inspect", response_class=HTMLResponse)
def inspect_page(request: Request, container_id: str) -> HTMLResponse:
    """Full `docker inspect` JSON of one container, loaded by static/js/logs.js."""
    containers = load_containers()
    container = next((c for c in containers or [] if c["id"] == container_id), None)
    context = {
        **page_context(containers),
        "refresh_seconds": None,  # reloading would ask the collector again
        "found": container is not None,
        "missing_text": f"Container {container_id} was not found. It may have been removed.",
        "section": ("Containers", "/"),
        "object_name": container["name"] if container else None,
        "object_href": f"/containers/{quote(container_id)}",
        "request_url": f"/containers/{quote(container_id)}/inspect",
        "hint": (
            "Environment variable values that look secret (names with PASSWORD, TOKEN, KEY, SECRET, "
            "AUTH, …, and passwords in URLs) are hidden by the collector; other values are shown "
            "as they are and may still contain secrets."
        ),
        "can_reveal": True,
    }
    return templates.TemplateResponse(
        request,
        "inspect.html",
        context,
        status_code=200 if container or containers is None else 404,
    )


@router.post("/containers/{container_id}/inspect", status_code=status.HTTP_202_ACCEPTED)
def request_inspect(
    container_id: str, reveal: bool = False, x_requested_by: str | None = Header(default=None)
) -> dict:
    """`reveal=true`: ask for unmasked environment values (the collector decides)."""
    # Same protection as the logs and Refresh buttons
    if x_requested_by != REQUIRED_HEADER_VALUE:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Missing header")
    container = _find_container(container_id)
    request_id = log_requests.create_request(
        config.get_trigger_dir(), container["id"], None, kind="inspect", reveal=reveal
    )
    if request_id is None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests are waiting, try again shortly",
        )
    return {"request_id": request_id}


@router.post("/containers/{container_id}/logs", status_code=status.HTTP_202_ACCEPTED)
def request_logs(
    container_id: str,
    lines: str = "100",
    x_requested_by: str | None = Header(default=None),
) -> dict:
    # Same protection as the Refresh button: other websites cannot add this header
    if x_requested_by != REQUIRED_HEADER_VALUE:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Missing header")
    parsed = log_requests.parse_lines(lines)
    if parsed is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid lines value")
    container = _find_container(container_id)

    request_id = log_requests.create_request(config.get_trigger_dir(), container["id"], parsed)
    if request_id is None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many log requests are waiting, try again shortly",
        )
    return {"request_id": request_id}


@router.get("/logs/{request_id}")
def get_logs(request_id: str) -> Response:
    """
    Polled by static/js/logs.js: 202 while the collector is working, then
    the text (logs or inspect JSON) exactly once (or an error), after which
    the files are deleted.
    """
    trigger_dir = config.get_trigger_dir()
    result = log_requests.get_result(trigger_dir, request_id)

    if result.state == "pending":
        return JSONResponse({"pending": True}, status_code=status.HTTP_202_ACCEPTED)
    if result.state == "unknown":
        return JSONResponse({"error": "Unknown or expired request"}, status_code=status.HTTP_404_NOT_FOUND)
    if result.state == "error" or result.log_path is None:
        log_requests.delete_result(trigger_dir, request_id)
        return JSONResponse({"error": result.message}, status_code=status.HTTP_502_BAD_GATEWAY)

    # Streamed from disk (can be up to the collector's size cap), deleted after sending
    return FileResponse(
        result.log_path,
        media_type="text/plain; charset=utf-8",
        headers={
            "X-Logs-Truncated": "1" if result.truncated else "0",
            # Container inspect: hidden values and whether "Show values" may be offered
            "X-Inspect-Masked": str(result.masked),
            "X-Inspect-Revealed": "1" if result.revealed else "0",
            "X-Inspect-Reveal-Allowed": "1" if result.reveal_allowed else "0",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
        background=BackgroundTask(log_requests.delete_result, trigger_dir, request_id),
    )
