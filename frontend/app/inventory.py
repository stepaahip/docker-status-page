"""
Images (and later volumes) for the dashboard: pure helpers that join them
with the container rows, then filter, search and sort. No database access
here, so everything is easy to unit test.

"In use" means used by any container, running or stopped: Docker will not
remove such an image with `docker image prune -a` either.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.routes.common import words_match

Image = Dict[str, Any]
Container = Dict[str, Any]

IMAGE_FILTERS = ("all", "used", "unused", "dangling")
IMAGE_SORT_KEYS = ("name", "size", "created", "containers")
IMAGES_DESCENDING_BY_DEFAULT = {"size", "created", "containers"}


def short_id(image_id: str) -> str:
    """'sha256:0123…' -> first 12 hex characters, like `docker image ls`."""
    return image_id.removeprefix("sha256:")[:12]


def url_id(image_id: str) -> str:
    """Image ID used in URLs: the hex part without the 'sha256:' prefix."""
    return image_id.removeprefix("sha256:")


def attach_containers(images: List[Image], containers: List[Container]) -> List[Image]:
    """
    Return copies of the images with extra keys:
    `containers` (containers created from the image), `dangling`,
    `display_name` (first tag or '<none>'), `short_id`, `url_id`.
    """
    by_image: Dict[str, List[Container]] = {}
    for c in containers:
        if c.get("image_id"):
            by_image.setdefault(c["image_id"], []).append(c)

    result = []
    for image in images:
        tags = image["tags"]
        result.append({
            **image,
            "containers": sorted(by_image.get(image["id"], []), key=lambda c: c["name"]),
            "dangling": not tags,
            "display_name": tags[0] if tags else "<none>",
            "short_id": short_id(image["id"]),
            "url_id": url_id(image["id"]),
        })
    return result


def find_image(images: List[Image], key: str) -> Optional[Image]:
    """Find an image by its URL ID (with or without 'sha256:')."""
    wanted = url_id(key)
    return next((i for i in images if i["url_id"] == wanted), None)


def filter_images(images: List[Image], state: str) -> List[Image]:
    if state == "used":
        return [i for i in images if i["containers"]]
    if state == "unused":
        return [i for i in images if not i["containers"]]
    if state == "dangling":
        return [i for i in images if i["dangling"]]
    return images


def image_counts(images: List[Image]) -> Dict[str, int]:
    return {s: len(filter_images(images, s)) for s in IMAGE_FILTERS}


def matches_image(image: Image, query: str) -> bool:
    """Search in tags, digests, ID, platform, labels and container names."""
    parts = [image["id"], *image["tags"], *image["digests"],
             image.get("architecture") or "", image.get("os") or ""]
    for key, value in image["labels"].items():
        parts += [key, value, f"{key}={value}"]
    parts += [c["name"] for c in image["containers"]]
    return words_match("\n".join(parts), query)


def sort_images(images: List[Image], key: str, descending: bool) -> List[Image]:
    """Sort by a column; unknown values (None) always go last."""
    def value(i: Image) -> Any:
        if key == "size":
            return i.get("size_bytes")
        if key == "created":
            return i.get("created_at")
        if key == "containers":
            return len(i["containers"])
        # name: tagged images first (alphabetically), dangling ones last
        return None if i["dangling"] else i["display_name"].lower()

    known = [i for i in images if value(i) is not None]
    unknown = [i for i in images if value(i) is None]
    known.sort(key=value, reverse=descending)
    unknown.sort(key=lambda i: i["id"])
    return known + unknown


def total_size(images: List[Image]) -> int:
    return sum(i.get("size_bytes") or 0 for i in images)
