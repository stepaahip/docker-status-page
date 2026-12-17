"""
Dashboard entry point.

Run from the frontend directory:
    uvicorn app.main:app --host 127.0.0.1 --port 8000
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app import config
from app.routes import (
    about,
    compose,
    containers,
    events,
    images,
    labels,
    logs,
    metrics,
    networks,
    refresh,
    settings,
    volumes,
)
from app.security_headers import SecurityHeadersMiddleware

STATIC_DIR = Path(__file__).parent / "static"

# Auto-generated API docs (/docs, /redoc, /openapi.json) are disabled: the
# dashboard is a set of read-only HTML pages and does not need to publish a
# description of its endpoints.
app = FastAPI(
    title="Docker Status Page",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

# Answer only requests addressed to an allowed host name (see config.get_allowed_hosts):
# protection against DNS rebinding. The container health check uses 127.0.0.1.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=config.get_allowed_hosts(), www_redirect=False)
# Security headers (CSP, anti-clickjacking, no caching of pages, ...). Added last, so it is the
# outermost middleware and also covers the "Invalid host header" answers.
app.add_middleware(SecurityHeadersMiddleware)

# Check the environment values read on every page once at start: a wrong value
# stops the dashboard with a clear message instead of an error on every page.
# (Values saved on the Settings page are checked when they are loaded.)
config.get_theme()
config.get_refresh_seconds()
config.get_stale_after_seconds()

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# Browsers ask for /favicon.ico on their own, e.g. when /metrics (plain text,
# no <link rel="icon">) is opened in a tab. Serve the icon instead of a 404.
@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> FileResponse:
    return FileResponse(STATIC_DIR / "img" / "favicon.ico", media_type="image/x-icon")


app.include_router(containers.router)
app.include_router(events.router)
app.include_router(about.router)
app.include_router(settings.router)
app.include_router(compose.router)
app.include_router(networks.router)
app.include_router(labels.router)
app.include_router(images.router)
app.include_router(volumes.router)
app.include_router(metrics.router)
app.include_router(refresh.router)
app.include_router(logs.router)


@app.get("/healthz")
def healthz() -> dict:
    """Liveness probe for the container health check (does not touch the DB)."""
    return {"status": "ok"}
