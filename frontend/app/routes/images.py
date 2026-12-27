"""Image list and image detail pages (read-only)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app import config
from app.db import fetch_host_usage, fetch_images
from app.inventory import (
    IMAGE_FILTERS,
    IMAGE_SORT_KEYS,
    IMAGES_DESCENDING_BY_DEFAULT,
    PRUNE_DANGLING_IMAGES,
    PRUNE_UNUSED_IMAGES,
    attach_containers,
    filter_images,
    find_image,
    image_counts,
    matches_image,
    sort_images,
    total_size,
)
from app.routes.common import load_containers, page_context
from app.templating import templates

router = APIRouter(prefix="/images")


def _load_images(containers: Optional[List[Dict[str, Any]]]) -> Optional[List[Dict[str, Any]]]:
    """Images joined with containers; None if the collector has no image data yet."""
    images = fetch_images(config.get_db_path())
    if images is None:
        return None
    return attach_containers(images, containers or [])


@router.get("", response_class=HTMLResponse)
def image_list(
    request: Request,
    q: Optional[str] = None,
    state: str = "all",
    sort: str = "name",
    order: Optional[str] = None,
) -> HTMLResponse:
    containers = load_containers()
    images = _load_images(containers)
    all_images = images or []

    if state not in IMAGE_FILTERS:
        state = "all"
    if sort not in IMAGE_SORT_KEYS:
        sort = "name"
    if order not in ("asc", "desc"):
        order = "desc" if sort in IMAGES_DESCENDING_BY_DEFAULT else "asc"
    query = (q or "").strip()

    shown = [i for i in all_images if matches_image(i, query)] if query else all_images
    counts = image_counts(shown)
    shown = sort_images(filter_images(shown, state), sort, descending=(order == "desc"))
    unused = filter_images(all_images, "unused")

    return templates.TemplateResponse(
        request,
        "images.html",
        {
            **page_context(containers),
            "images": shown,
            "no_images": images is None,
            "image_total": len(all_images),
            "image_size": total_size(all_images),
            "unused_total": len(unused),
            "unused_size": total_size(unused),
            "counts": counts,
            "query": query,
            "state": state,
            "sort": sort,
            "order": order,
            # Real disk usage (shared layers counted once), from `docker system df`
            "layers_usage": fetch_host_usage(config.get_db_path()).get("image_layers_bytes"),
            "prune_unused": PRUNE_UNUSED_IMAGES,
            "prune_dangling": PRUNE_DANGLING_IMAGES,
        },
    )


@router.get("/{image_id}", response_class=HTMLResponse)
def image_detail(request: Request, image_id: str) -> HTMLResponse:
    containers = load_containers()
    image = find_image(_load_images(containers) or [], image_id)
    return templates.TemplateResponse(
        request,
        "image.html",
        {
            **page_context(containers),
            "image": image,
            "image_id": image_id,
            # used by the shared container table
            "containers": image["containers"] if image else [],
        },
        status_code=200 if image or containers is None else 404,
    )
