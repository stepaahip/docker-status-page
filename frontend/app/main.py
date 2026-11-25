"""
Dashboard entry point.

Run from the frontend directory:
    uvicorn app.main:app --host 127.0.0.1 --port 8000
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.routes import compose, containers, images, labels, logs, metrics, networks, refresh, volumes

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

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.include_router(containers.router)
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
