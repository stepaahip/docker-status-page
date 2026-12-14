"""Page layout shared by all pages: colour theme, header, footer and the About page."""

import pytest

from app import config
from tests.test_routes import add_row


@pytest.fixture(autouse=True)
def release_build(monkeypatch):
    monkeypatch.setenv("APP_VERSION", "1.3.0")
    monkeypatch.setenv("GIT_COMMIT", "0154dbf")
    monkeypatch.delenv("DASHBOARD_THEME", raising=False)


# --- Theme --------------------------------------------------------------------


def test_default_theme_is_light(db_path, client):
    add_row(db_path)
    assert '<html lang="en" data-theme="light">' in client.get("/").text


def test_system_theme_follows_the_browser(db_path, client, monkeypatch):
    """No data-theme attribute: the CSS follows the browser / OS setting."""
    monkeypatch.setenv("DASHBOARD_THEME", "system")
    add_row(db_path)
    html = client.get("/").text
    assert '<html lang="en">' in html
    assert "data-theme" not in html


@pytest.mark.parametrize("theme", ["light", "dark", " DARK "])
def test_fixed_theme(db_path, client, monkeypatch, theme):
    monkeypatch.setenv("DASHBOARD_THEME", theme)
    add_row(db_path)
    expected = theme.strip().lower()
    assert f'<html lang="en" data-theme="{expected}">' in client.get("/").text


def test_theme_setting(monkeypatch):
    monkeypatch.setenv("DASHBOARD_THEME", "")
    assert config.get_theme() == "light"
    monkeypatch.setenv("DASHBOARD_THEME", "blue")
    with pytest.raises(ValueError, match="DASHBOARD_THEME must be one of light, dark, system"):
        config.get_theme()


# --- Header and footer ----------------------------------------------------------


def test_version_is_above_the_buttons(db_path, client):
    add_row(db_path)
    html = client.get("/").text
    side = html[html.index('<div class="header-side">') :]
    assert side.index('class="app-version"') < side.index('<div class="header-actions">')


def test_footer_on_every_page(db_path, client):
    add_row(db_path)
    for path in ("/", "/images", "/volumes", "/networks", "/compose", "/labels", "/about"):
        html = client.get(path).text
        footer = html[html.index('<footer class="page-footer">') :]
        assert '<a href="/about">About</a>' in footer
        assert f'href="{config.PROJECT_URL}"' in footer
        assert "docker-status-page v1.3.0 (0154dbf)" in footer
        assert "MIT License" in footer
        assert "Created with curiosity, coffee" in footer
        # Hidden until the page is scrolled down (js/to-top.js)
        assert 'id="to-top" class="to-top"' in footer
        assert "js/to-top.js" in footer


def test_footer_without_commit(db_path, client, monkeypatch):
    monkeypatch.delenv("GIT_COMMIT")
    add_row(db_path)
    footer = client.get("/").text.split('<footer class="page-footer">')[1]
    assert "docker-status-page v1.3.0 ·" in footer


# --- About page -------------------------------------------------------------------


def test_about_page(db_path, client):
    add_row(db_path)
    html = client.get("/about").text
    assert "<title>About · Docker Status Page</title>" in html
    assert "read-only" in html
    assert "v1.3.0" in html
    assert f"{config.PROJECT_URL}/blob/main/SECURITY.md" in html


def test_about_page_without_data(client):
    """The About page works before the collector wrote anything (no "No data yet" notice)."""
    response = client.get("/about")
    assert response.status_code == 200
    assert "Docker Status Page</h2>" in response.text
    assert "No data yet" not in response.text


def test_static_files_have_a_version_in_their_url(db_path, client):
    """CSS and JavaScript URLs change with their content, so browsers never mix old CSS with new HTML."""
    from app.templating import static_files_version

    add_row(db_path)
    html = client.get("/").text
    version = static_files_version()
    assert f'/static/css/style.css?v={version}"' in html
    assert f'/static/js/refresh.js?v={version}"' in html


def test_static_files_version_changes_with_content(tmp_path):
    from app.templating import static_files_version

    (tmp_path / "css").mkdir()
    style = tmp_path / "css" / "style.css"
    style.write_text("body { color: red; }")
    first = static_files_version(tmp_path)
    assert first == static_files_version(tmp_path)
    style.write_text("body { color: blue; }")
    assert static_files_version(tmp_path) != first
