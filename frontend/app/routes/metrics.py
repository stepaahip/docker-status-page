"""Prometheus scrape endpoint."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

from app import config
from app.compose import group_projects
from app.db import count_events_by_action, fetch_host_usage, fetch_images, fetch_networks, fetch_volumes
from app.events import since_nano
from app.inventory import attach_containers, attach_volume_usage
from app.metrics import render_metrics
from app.networks import attach_network_usage
from app.routes.common import load_containers

router = APIRouter()

# Content type of the Prometheus text format
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


@router.get("/metrics", response_class=PlainTextResponse)
def metrics() -> PlainTextResponse:
    db_path = config.get_db_path()
    containers = load_containers()
    images = fetch_images(db_path)
    volumes = fetch_volumes(db_path)
    networks = fetch_networks(db_path)
    text = render_metrics(
        containers,
        # "unused" needs to know which containers use each image / volume
        images=attach_containers(images, containers or []) if images is not None else None,
        volumes=attach_volume_usage(volumes, containers or []) if volumes is not None else None,
        host_usage=fetch_host_usage(db_path),
        projects=group_projects(containers, volumes) if containers is not None else None,
        networks=attach_network_usage(networks, containers or []) if networks is not None else None,
        events_last_hour=count_events_by_action(db_path, since_nano("1h")),
    )
    return PlainTextResponse(text, media_type=CONTENT_TYPE)
