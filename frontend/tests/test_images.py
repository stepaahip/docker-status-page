"""Tests for the Images pages and the image helpers."""

import json
import sqlite3
from contextlib import closing

from app import inventory
from tests.test_routes import IMAGES_SCHEMA, add_row, iso

NGINX = "sha256:" + "1" * 64  # used by the default container row
OLD = "sha256:" + "2" * 64
DANGLING = "sha256:" + "3" * 64
# Short IDs as shown in the table (tags are rendered with <wbr> break hints)
NGINX_SHORT, OLD_SHORT, DANGLING_SHORT = "1" * 12, "2" * 12, "3" * 12


def add_image(db_path, image_id, tags=(), size=1000, labels=None, digests=(), command="run"):
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute(IMAGES_SCHEMA)
        conn.execute(
            "INSERT INTO images VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                image_id,
                json.dumps(list(tags)),
                json.dumps(list(digests)),
                iso(3600),
                size,
                json.dumps(labels or {}),
                "amd64",
                "linux",
                iso(5),
                command,
                "/app",
            ),
        )


def setup_images(db_path):
    add_row(db_path)  # container "web" uses NGINX
    add_image(db_path, NGINX, ["nginx:1.27", "nginx:latest"], size=200, labels={"maintainer": "NGINX"})
    add_image(db_path, OLD, ["redis:7"], size=500)
    add_image(db_path, DANGLING, [], size=300)


# --- helpers ---------------------------------------------------------------


def image(image_id, tags, size=None, created=None, command=None, digests=()):
    return {
        "id": image_id,
        "tags": tags,
        "digests": list(digests),
        "labels": {},
        "size_bytes": size,
        "created_at": created,
        "architecture": "amd64",
        "os": "linux",
        "command": command,
        "working_dir": "/app",
    }


def test_attach_containers_and_flags():
    images = inventory.attach_containers(
        [image(NGINX, ["nginx:1.27"]), image(DANGLING, [])],
        [{"name": "b", "image_id": NGINX}, {"name": "a", "image_id": NGINX}, {"name": "x", "image_id": None}],
    )
    nginx, dangling = images
    assert [c["name"] for c in nginx["containers"]] == ["a", "b"]
    assert nginx["short_id"] == "1" * 12 and nginx["url_id"] == "1" * 64
    assert dangling["dangling"] is True and dangling["display_name"] == "<untagged>"
    assert inventory.image_counts(images) == {"all": 2, "used": 1, "unused": 1, "dangling": 1}


def test_sort_images_unknown_values_last():
    images = inventory.attach_containers(
        [
            image("sha256:a", ["b:1"], size=5),
            image("sha256:b", [], size=None),
            image("sha256:c", ["a:1"], size=9),
        ],
        [],
    )
    assert [i["id"] for i in inventory.sort_images(images, "size", True)] == [
        "sha256:c",
        "sha256:a",
        "sha256:b",
    ]
    assert [i["id"] for i in inventory.sort_images(images, "name", False)] == [
        "sha256:c",
        "sha256:a",
        "sha256:b",
    ]


def test_find_image_accepts_prefix_or_not():
    images = inventory.attach_containers([image(NGINX, ["nginx:1.27"])], [])
    assert inventory.find_image(images, "1" * 64)["id"] == NGINX
    assert inventory.find_image(images, NGINX)["id"] == NGINX
    assert inventory.find_image(images, "nope") is None


# --- pages -----------------------------------------------------------------


def test_images_page_lists_flags_and_summary(db_path, client):
    setup_images(db_path)
    html = client.get("/images").text
    assert 'href="/images/' + "1" * 64 + '"' in html
    assert "nginx:latest" in html  # extra tags are shown too
    assert "dangling" in html
    assert "3 images" in html
    assert "unused: 2 (800 B)" in html
    assert 'aria-current="page">Images' in html


def test_images_filters_and_search(db_path, client):
    setup_images(db_path)
    unused = client.get("/images", params={"state": "unused"}).text
    assert OLD_SHORT in unused and NGINX_SHORT not in unused

    dangling = client.get("/images", params={"state": "dangling"}).text
    assert DANGLING_SHORT in dangling and OLD_SHORT not in dangling

    # Search also finds images by the name of a container using them
    by_container = client.get("/images", params={"q": "web"}).text
    assert NGINX_SHORT in by_container and OLD_SHORT not in by_container


def test_images_sort_by_size(db_path, client):
    setup_images(db_path)
    html = client.get("/images", params={"sort": "size"}).text
    assert html.index(OLD_SHORT) < html.index(DANGLING_SHORT) < html.index(NGINX_SHORT)


def test_image_detail(db_path, client):
    setup_images(db_path)
    html = client.get("/images/" + "1" * 64).text
    assert NGINX in html
    assert 'href="/containers/abc"' in html  # containers using the image
    assert "maintainer" in html and "linux/amd64" in html

    assert client.get("/images/" + "9" * 64).status_code == 404


def test_container_pages_link_to_image(db_path, client):
    setup_images(db_path)
    link = 'href="/images/' + "1" * 64 + '"'
    assert link in client.get("/").text
    assert link in client.get("/containers/abc").text


def test_images_page_before_collector_upgrade(db_path, client):
    add_row(db_path)  # containers table only, no images table yet
    html = client.get("/images").text
    assert "No image data yet" in html


# --- origin of dangling images and remove commands -------------------------


def test_dangling_image_named_from_digest_or_similar_build():
    images = inventory.attach_containers(
        [
            image("sha256:new", ["myapp:local"], command="uvicorn app.main:app"),
            image("sha256:old", [], command="uvicorn app.main:app"),
            image("sha256:pulled", [], digests=["httpd@sha256:abc"]),
            image("sha256:other", [], command="python -m other"),
        ],
        [],
    )
    new, old, pulled, other = images
    assert old["similar_to"] == ["myapp:local"] and old["display_name"] == "<untagged>"
    assert new["similar_to"] == []  # only dangling images get the hint
    assert pulled["display_name"] == "httpd"
    assert other["similar_to"] == []


def test_remove_commands():
    images = inventory.attach_containers(
        [
            image("sha256:" + "a" * 64, ["nginx:1.27", "nginx:latest"]),
            image("sha256:" + "b" * 64, []),
            image("sha256:" + "c" * 64, ["used:1"]),
        ],
        [{"name": "web", "image_id": "sha256:" + "c" * 64}],
    )
    tagged, dangling, used = images
    # All tags: `docker rmi <one tag>` would only untag while others remain
    assert tagged["remove_command"] == "docker rmi nginx:1.27 nginx:latest"
    assert dangling["remove_command"] == "docker rmi " + "b" * 12
    assert used["remove_command"] is None


def test_images_page_copy_buttons_and_bulk_commands(db_path, client):
    setup_images(db_path)
    html = client.get("/images").text
    assert 'data-copy="docker rmi redis:7"' in html
    assert 'data-copy="docker rmi ' + DANGLING_SHORT + '"' in html
    assert "docker rmi nginx" not in html  # used by a container: no command
    assert "docker image prune" not in html  # bulk commands only with their filter

    assert 'data-copy="docker image prune -a"' in client.get("/images", params={"state": "unused"}).text
    dangling = client.get("/images", params={"state": "dangling"}).text
    assert 'data-copy="docker image prune"' in dangling and "prune -a" not in dangling


def test_images_real_disk_usage_from_host_usage(db_path, client):
    setup_images(db_path)
    assert "on disk:" not in client.get("/images").text  # not measured yet
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute(
            "CREATE TABLE host_usage (key TEXT PRIMARY KEY, value INTEGER, measured_at TEXT NOT NULL)"
        )
        conn.execute("INSERT INTO host_usage VALUES ('image_layers_bytes', 600, ?)", (iso(30),))
    assert "on disk: 600 B" in client.get("/images").text


def test_untagged_name_and_copy_only_button(db_path, client):
    setup_images(db_path)
    html = client.get("/images").text
    assert "&lt;untagged&gt;" in html and "&lt;none&gt;" not in html
    assert "<code>docker rmi redis:7</code>" not in html  # per-row: only the button
