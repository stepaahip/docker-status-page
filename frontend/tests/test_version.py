"""Version in the page header and in /metrics (from APP_VERSION / GIT_COMMIT / BUILD_DATE)."""

import pytest

from app.templating import version_label
from tests.test_routes import add_row


@pytest.fixture(autouse=True)
def no_version(monkeypatch):
    for name in ("APP_VERSION", "GIT_COMMIT", "BUILD_DATE"):
        monkeypatch.delenv(name, raising=False)


def test_header_shows_dev_without_version(db_path, client):
    add_row(db_path)
    html = client.get("/").text
    assert '<span class="app-version"' in html
    assert ">\n        dev</span>" in html


def test_header_shows_release_version_with_commit(db_path, client, monkeypatch):
    monkeypatch.setenv("APP_VERSION", "1.0.0")
    monkeypatch.setenv("GIT_COMMIT", "abc1234")
    monkeypatch.setenv("BUILD_DATE", "2026-11-29T10:00:00Z")
    add_row(db_path)
    html = client.get("/").text
    assert "v1.0.0</span>" in html
    assert 'title="Version 1.0.0 · commit abc1234 · built 2026-11-29T10:00:00Z"' in html


def test_version_shown_without_data(client):
    """The header (and the version) is there even before the collector wrote anything."""
    assert "dev</span>" in client.get("/").text


def test_build_info_metric(client, monkeypatch):
    monkeypatch.setenv("APP_VERSION", "1.0.0-3-gabc1234")
    monkeypatch.setenv("GIT_COMMIT", "abc1234")
    text = client.get("/metrics").text
    assert "# TYPE docker_status_build_info gauge" in text
    assert 'docker_status_build_info{version="1.0.0-3-gabc1234",revision="abc1234"} 1' in text


@pytest.mark.parametrize(
    "version, label",
    [
        ("1.0.0", "v1.0.0"),
        ("1.0.0-3-gabc1234", "v1.0.0-3-gabc1234"),
        ("dev", "dev"),
        ("189fd56", "189fd56"),  # commit hash before the first tag: no "v"
    ],
)
def test_version_label(version, label):
    assert version_label(version) == label
