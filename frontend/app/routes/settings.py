"""
Settings page. Shows every editable setting with its source and sends changes
to the collector as request files (see app/settings.py); it never writes the
database itself.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Body, Header, HTTPException, Request, status
from fastapi.responses import HTMLResponse, JSONResponse

from app import config, db
from app import settings as app_settings
from app.routes.common import load_containers, page_context
from app.routes.refresh import REQUIRED_HEADER_VALUE
from app.templating import templates

router = APIRouter(prefix="/settings")


@router.get("", response_class=HTMLResponse)
def settings_page(request: Request) -> HTMLResponse:
    db_path = config.get_db_path()
    dashboard = app_settings.load_dashboard_settings(db_path)
    collector_status = db.fetch_app_status(db_path, "settings")
    fields = app_settings.page_fields(dashboard, collector_status)
    errors = [e for e in (dashboard.error, (collector_status or {}).get("error")) if e]
    read_only = dict((collector_status or {}).get("read_only") or {})
    read_only["DASHBOARD_ALLOWED_HOSTS"] = ",".join(config.get_allowed_hosts())
    # Saved values, also ones that were ignored: "Reset all" removes them
    saved_keys = sorted(db.fetch_ui_settings(db_path))
    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            **page_context(load_containers()),
            # No auto-refresh: it would reset half-edited fields
            "refresh_seconds": None,
            "fields": fields,
            "collector_available": collector_status is not None,
            "errors": errors,
            "read_only": read_only,
            "saved_keys": saved_keys,
        },
    )


@router.post("", status_code=status.HTTP_202_ACCEPTED)
def request_change(
    changes: Annotated[dict, Body(embed=True)],
    x_requested_by: str | None = Header(default=None),
) -> dict:
    """Body: {"changes": {"KEY": "value" | null}}; null = Reset to .env."""
    # Same protection as the Refresh button: other websites cannot send this header
    if x_requested_by != REQUIRED_HEADER_VALUE:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Missing header")
    try:
        checked = app_settings.check_changes(changes)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from None
    request_id = app_settings.create_request(config.get_trigger_dir(), checked)
    if request_id is None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many changes are waiting for the collector",
        )
    return {"request_id": request_id}


@router.get("/requests/{request_id}")
def request_result(request_id: str) -> JSONResponse:
    """Polled by static/js/settings.js until the collector has answered."""
    state, message = app_settings.take_result(config.get_trigger_dir(), request_id)
    if state == "unknown":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown request")
    code = status.HTTP_202_ACCEPTED if state == "pending" else status.HTTP_200_OK
    return JSONResponse({"state": state, "message": message}, status_code=code)
