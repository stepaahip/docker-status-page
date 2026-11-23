"""Prometheus scrape endpoint."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

from app.metrics import render_metrics
from app.routes.common import load_containers

router = APIRouter()

# Content type of the Prometheus text format
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


@router.get("/metrics", response_class=PlainTextResponse)
def metrics() -> PlainTextResponse:
    return PlainTextResponse(render_metrics(load_containers()), media_type=CONTENT_TYPE)
