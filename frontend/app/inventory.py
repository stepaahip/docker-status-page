"""
Images and volumes for the dashboard: pure helpers that join them with the
container rows, then filter, search and sort. No database access here, so
everything is easy to unit test.

"In use" means used by any container, running or stopped: Docker will not
remove such an image or volume with `prune` either.
"""

from __future__ import annotations

import shlex
from typing import Any, Dict, List, Optional, Tuple

from app.routes.common import words_match
from app.templating import parse_time

Image = Dict[str, Any]
Container = Dict[str, Any]

IMAGE_FILTERS = ("all", "used", "unused", "dangling")
IMAGE_SORT_KEYS = ("name", "size", "created", "containers")
IMAGES_DESCENDING_BY_DEFAULT = {"size", "created", "containers"}

# Commands the user can copy and run on the host. The dashboard itself never
# removes anything; it only shows the command text.
PRUNE_UNUSED_IMAGES = "docker image prune -a"  # every image no container uses
PRUNE_DANGLING_IMAGES = "docker image prune"  # untagged images only


def short_id(image_id: str) -> str:
    """'sha256:0123…' -> first 12 hex characters, like `docker image ls`."""
    return image_id.removeprefix("sha256:")[:12]


def url_id(image_id: str) -> str:
    """Image ID used in URLs: the hex part without the 'sha256:' prefix."""
    return image_id.removeprefix("sha256:")


def repository_from_digest(digests: List[str]) -> Optional[str]:
    """'httpd@sha256:…' -> 'httpd'. Pulled images keep this even without a tag."""
    for digest in digests:
        repo, sep, _ = digest.partition("@")
        if sep and repo and repo != "<none>":
            return repo
    return None


def _build_key(image: Image) -> Optional[Tuple[Any, ...]]:
    """
    What a rebuild of the same Dockerfile usually keeps: command, workdir,
    platform. Images with the same key are probably builds of one project.
    None if the image has no command (nothing reliable to compare).
    """
    if not image.get("command"):
        return None
    return (image["command"], image.get("working_dir"), image.get("architecture"), image.get("os"))


def remove_command(image: Image) -> Optional[str]:
    """
    Command to remove one image, or None if a container still uses it
    (Docker would refuse; the container has to be removed first).
    All tags are listed, because `docker rmi <tag>` only removes that tag
    while others still point to the image.
    """
    if image["containers"]:
        return None
    if image["dangling"]:
        return f"docker rmi {image['short_id']}"
    return "docker rmi " + " ".join(shlex.quote(tag) for tag in image["tags"])


def attach_containers(images: List[Image], containers: List[Container]) -> List[Image]:
    """
    Return copies of the images with extra keys:
    `containers` (containers created from the image), `dangling`,
    `display_name` (first tag; for dangling images the repository from the
    digest or '<untagged>'), `similar_to` (tags of images with the same command:
    a dangling one is then most likely an older build), `remove_command`,
    `short_id`, `url_id`.
    """
    by_image: Dict[str, List[Container]] = {}
    for c in containers:
        if c.get("image_id"):
            by_image.setdefault(c["image_id"], []).append(c)

    # Tagged images by build key, to name dangling images that look the same
    tagged_by_key: Dict[Tuple[Any, ...], List[str]] = {}
    for image in images:
        key = _build_key(image)
        if key and image["tags"]:
            tagged_by_key.setdefault(key, []).append(image["tags"][0])

    result = []
    for image in images:
        tags = image["tags"]
        dangling = not tags
        key = _build_key(image)
        item = {
            **image,
            "containers": sorted(by_image.get(image["id"], []), key=lambda c: c["name"]),
            "dangling": dangling,
            # "<untagged>" like the newer `docker image ls` output
            "display_name": tags[0] if tags else (repository_from_digest(image["digests"]) or "<untagged>"),
            "similar_to": sorted(tagged_by_key.get(key, [])) if dangling and key else [],
            "short_id": short_id(image["id"]),
            "url_id": url_id(image["id"]),
        }
        item["remove_command"] = remove_command(item)
        result.append(item)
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
    """
    Search in ID, tags, digests, "likely an older build of" tags, platform,
    command, labels and container names.
    """
    parts = [
        image["id"],
        *image["tags"],
        *image["digests"],
        *image["similar_to"],
        image.get("architecture") or "",
        image.get("os") or "",
        image.get("command") or "",
    ]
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
    """Sum of image sizes; layers shared between images are counted for each image."""
    return sum(i.get("size_bytes") or 0 for i in images)


# --- Volumes ---------------------------------------------------------------

Volume = Dict[str, Any]

VOLUME_FILTERS = ("all", "used", "unused", "anonymous")
VOLUME_SORT_KEYS = ("name", "size", "created", "containers")
VOLUMES_DESCENDING_BY_DEFAULT = {"size", "created", "containers"}

# `-a` (Docker 23+): all unused volumes; without it only anonymous ones
PRUNE_UNUSED_VOLUMES = "docker volume prune -a"
PRUNE_ANONYMOUS_VOLUMES = "docker volume prune"


def attach_volume_usage(volumes: List[Volume], containers: List[Container]) -> List[Volume]:
    """
    Return copies of the volumes with extra keys:
    `mounts` ([{"container", "destination", "read_only"}] sorted by container
    name), `containers` (unique containers), `display_name` (anonymous
    volumes get a short hash), `remove_command` (None while in use).
    """
    usage: Dict[str, List[Dict[str, Any]]] = {}
    for c in containers:
        for m in c.get("mounts", []):
            if m.get("type") == "volume" and m.get("name"):
                usage.setdefault(m["name"], []).append(
                    {
                        "container": c,
                        "destination": m.get("destination"),
                        "read_only": bool(m.get("read_only")),
                    }
                )

    result = []
    for volume in volumes:
        mounts = sorted(usage.get(volume["name"], []), key=lambda u: u["container"]["name"])
        unique = {u["container"]["id"]: u["container"] for u in mounts}
        name = volume["name"]
        result.append(
            {
                **volume,
                "mounts": mounts,
                "containers": sorted(unique.values(), key=lambda c: c["name"]),
                "display_name": name[:12] if volume["anonymous"] and len(name) == 64 else name,
                "remove_command": None if mounts else f"docker volume rm {shlex.quote(name)}",
            }
        )
    return result


def find_volume(volumes: List[Volume], name: str) -> Optional[Volume]:
    return next((v for v in volumes if v["name"] == name), None)


def filter_volumes(volumes: List[Volume], state: str) -> List[Volume]:
    if state == "used":
        return [v for v in volumes if v["containers"]]
    if state == "unused":
        return [v for v in volumes if not v["containers"]]
    if state == "anonymous":
        return [v for v in volumes if v["anonymous"]]
    return volumes


def volume_counts(volumes: List[Volume]) -> Dict[str, int]:
    return {s: len(filter_volumes(volumes, s)) for s in VOLUME_FILTERS}


def matches_volume(volume: Volume, query: str) -> bool:
    """Search in name, driver, Compose project, labels, options, containers and mount paths."""
    parts = [volume["name"], volume.get("driver") or "", volume.get("compose_project") or ""]
    for key, value in volume["labels"].items():
        parts += [key, value, f"{key}={value}"]
    for key, value in volume["options"].items():
        parts += [key, value]
    for u in volume["mounts"]:
        parts += [u["container"]["name"], u["destination"] or ""]
    return words_match("\n".join(parts), query)


def sort_volumes(volumes: List[Volume], key: str, descending: bool) -> List[Volume]:
    """
    Sort by a column; unknown values (None, e.g. not measured) always go last.
    Sorting by name puts named volumes before anonymous ones.
    """

    def value(v: Volume) -> Any:
        if key == "size":
            return v.get("size_bytes")
        if key == "created":
            # Volume times carry the host's UTC offset: compare real moments, not text
            return parse_time(v.get("created_at"))
        if key == "containers":
            return len(v["containers"])
        return (v["anonymous"], v["name"].lower())

    known = [v for v in volumes if value(v) is not None]
    unknown = [v for v in volumes if value(v) is None]
    known.sort(key=value, reverse=descending)
    return known + sorted(unknown, key=lambda v: v["name"])


def total_volume_size(volumes: List[Volume]) -> Optional[int]:
    """Sum of measured sizes; None if no volume has been measured yet."""
    sizes = [v["size_bytes"] for v in volumes if v.get("size_bytes") is not None]
    return sum(sizes) if sizes else None


def sizes_measured_at(volumes: List[Volume]) -> Optional[str]:
    """Time of the latest `docker system df` measurement; None if never measured."""
    times = [v["size_measured_at"] for v in volumes if v.get("size_measured_at")]
    return max(times) if times else None
