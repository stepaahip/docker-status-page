"""Tests for Docker Compose project grouping and pages."""

import json

from app import compose
from app.metrics import render_metrics
from tests.test_routes import add_row
from tests.test_volumes import add_volume

LABELS = {
    "com.docker.compose.project": "shop",
    "com.docker.compose.project.working_dir": "/srv/shop",
    "com.docker.compose.project.config_files": "/srv/shop/compose.yml,/srv/shop/compose.prod.yml",
    "com.docker.compose.version": "2.29.0",
}


def c(cid, name, service, status="running", project="shop", labels=None, **kw):
    base = {
        "id": cid,
        "name": name,
        "status": status,
        "compose_project": project,
        "compose_service": service,
        "image": f"{service}:1",
        "networks": [f"{project}_default"],
        "mounts": [],
        "labels": labels if labels is not None else dict(LABELS),
        "exit_code": 0,
        "health": None,
        "restart_count": 0,
        "oom_killed": False,
        "ports": [],
    }
    base.update(kw)
    return base


def test_group_projects_states_services_and_paths():
    containers = [
        c("1", "shop-web-1", "web"),
        c("2", "shop-web-2", "web"),
        c(
            "3",
            "shop-db-1",
            "db",
            status="exited",
            exit_code=1,
            mounts=[{"type": "volume", "name": "shop_db"}],
        ),
        c("4", "blog-app-1", "app", project="blog", labels={}),
        c("5", "lonely", None, project=None, labels={}),
    ]
    volumes = [
        {"name": "old_data", "compose_project": "legacy"},
        {"name": "shop_db", "compose_project": "shop"},
    ]
    blog, shop, legacy = compose.group_projects(containers, volumes)  # "down" last

    assert (shop["state"], shop["running"], shop["total"], shop["problems"]) == ("partial", 2, 3, 1)
    assert [(s["name"], s["running"], s["total"]) for s in shop["services"]] == [("db", 0, 1), ("web", 2, 2)]
    assert shop["working_dir"] == "/srv/shop"
    assert shop["config_files"] == ["/srv/shop/compose.yml", "/srv/shop/compose.prod.yml"]
    assert shop["volumes"] == ["shop_db"] and shop["networks"] == ["shop_default"]

    assert blog["state"] == "running" and blog["config_files"] == []
    assert legacy["state"] == "down" and legacy["total"] == 0 and legacy["volumes"] == ["old_data"]
    assert compose.standalone_count(containers) == 1
    assert compose.project_counts([blog, legacy, shop]) == {
        "all": 3,
        "running": 1,
        "partial": 1,
        "stopped": 0,
        "down": 1,
    }


def test_project_commands():
    (shop,) = compose.group_projects([c("1", "shop-web-1", "web")])
    commands = {x["title"]: x["command"] for x in shop["commands"]}
    assert commands["Status"] == "docker compose -p shop ps -a"
    assert commands["Start / update"] == (
        "docker compose -p shop -f /srv/shop/compose.yml -f /srv/shop/compose.prod.yml up -d"
    )

    # Without the compose file path only name-based commands are offered
    (blog,) = compose.group_projects([c("2", "x", "app", project="blog", labels={})])
    assert [x["title"] for x in blog["commands"]] == ["Status", "Logs"]


def test_search_projects():
    (shop,) = compose.group_projects([c("1", "shop-web-1", "web")])
    assert compose.matches_project(shop, "web:1")  # image
    assert compose.matches_project(shop, "/srv/shop")  # directory
    assert not compose.matches_project(shop, "nothing")


def test_compose_metrics():
    projects = compose.group_projects([c("1", "a", "web"), c("2", "b", "db", status="exited")])
    text = render_metrics([], projects=projects).splitlines()
    assert "docker_status_compose_projects 1" in text
    assert 'docker_status_compose_project_containers{project="shop"} 2' in text
    assert 'docker_status_compose_project_containers_running{project="shop"} 1' in text


# --- pages -----------------------------------------------------------------


def add_compose_rows(db_path):
    add_row(db_path, id="a1", name="shop-web-1", labels=json.dumps(LABELS))
    add_row(
        db_path,
        id="a2",
        name="shop-db-1",
        compose_service="db",
        status="exited",
        exit_code=1,
        labels=json.dumps(LABELS),
    )
    add_row(db_path, id="b1", name="lonely", is_compose=0, compose_project=None, compose_service=None)


def test_compose_list_page(db_path, client):
    add_compose_rows(db_path)
    html = client.get("/compose").text
    assert 'href="/compose/shop"' in html
    assert "partial" in html and "1/2 running" in html
    assert "1 container not in Compose" in html
    assert 'aria-current="page">Compose' in html

    assert "No projects match" in client.get("/compose", params={"state": "stopped"}).text
    assert 'href="/compose/shop"' in client.get("/compose", params={"q": "/srv/shop"}).text


def test_compose_project_page(db_path, client):
    add_compose_rows(db_path)
    html = client.get("/compose/shop").text
    assert "/srv/shop/compose.prod.yml" in html and "/srv/shop" in html
    assert 'data-copy="docker compose -p shop ps -a"' in html
    assert 'href="/containers/a1"' in html and 'href="/containers/a2"' in html
    assert client.get("/compose/nope").status_code == 404


def test_down_project_from_volumes(db_path, client):
    add_row(db_path, is_compose=0, compose_project=None, compose_service=None)
    add_volume(db_path, "legacy_data", project="legacy")
    html = client.get("/compose/legacy").text
    assert "only its volumes remain" in html and 'href="/volumes/legacy_data"' in html


def test_container_and_volume_pages_link_to_project(db_path, client):
    add_compose_rows(db_path)
    add_volume(db_path, "shop_static", project="shop")
    assert 'href="/compose/shop"' in client.get("/containers/a1").text
    assert 'href="/compose/shop"' in client.get("/").text
    assert 'href="/compose/shop"' in client.get("/volumes/shop_static").text
