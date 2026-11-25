"""
Manual refresh endpoints. They only ask the collector to run a collection
pass sooner; they never touch Docker or the database.
"""

from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, status

from app import config, trigger

router = APIRouter(prefix="/refresh")

# Sent by our own JavaScript. A custom header cannot be added by a plain
# HTML form on another site, and cross-site fetch() with it needs CORS
# approval we never give. This blocks other pages from triggering refreshes.
REQUIRED_HEADER_VALUE = "dashboard"


@router.post("", status_code=status.HTTP_202_ACCEPTED)
def request_refresh(x_requested_by: str | None = Header(default=None)) -> dict:
    if x_requested_by != REQUIRED_HEADER_VALUE:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Missing header")
    created = trigger.request_refresh(config.get_trigger_dir())
    return {"pending": True, "created": created}


@router.get("/status")
def refresh_status() -> dict:
    """Polled by static/js/refresh.js; pending=false: the pass is done (or the request expired)."""
    return {"pending": trigger.is_pending(config.get_trigger_dir())}
