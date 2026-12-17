"""Security headers on every response, and reflected query values staying harmless."""

import pytest

from app.security_headers import CONTENT_SECURITY_POLICY
from tests.test_routes import add_row


@pytest.mark.parametrize("path", ["/", "/events", "/settings", "/metrics", "/healthz", "/no-such-page"])
def test_pages_get_security_headers_and_no_caching(db_path, client, path):
    add_row(db_path)
    headers = client.get(path).headers

    assert headers["content-security-policy"] == CONTENT_SECURITY_POLICY
    assert "default-src 'self'" in CONTENT_SECURITY_POLICY
    assert "frame-ancestors 'none'" in CONTENT_SECURITY_POLICY
    assert headers["x-frame-options"] == "DENY"
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "same-origin"
    assert "camera=()" in headers["permissions-policy"]
    assert headers["cache-control"] == "no-store"
    assert headers["cross-origin-embedder-policy"] == "require-corp"


def test_static_files_stay_cacheable(client):
    headers = client.get("/static/css/style.css").headers
    assert headers["x-content-type-options"] == "nosniff"
    assert "no-store" not in headers.get("cache-control", "")


def test_wrong_host_answer_also_has_headers(client):
    response = client.get("/", headers={"Host": "evil.example"})
    assert response.status_code == 400
    assert response.headers["x-frame-options"] == "DENY"


@pytest.mark.parametrize("path", ["/", "/images", "/volumes", "/networks", "/compose", "/events"])
def test_reflected_query_values_cannot_break_out_of_attributes(db_path, client, path):
    # OWASP ZAP 10031 "User Controllable HTML Attribute": unknown values fall back to the
    # defaults, and what is copied into links is URL-encoded and HTML-escaped
    add_row(db_path)
    evil = '"><script>alert(1)</script>'
    html = client.get(path, params={"sort": evil, "state": evil, "order": evil, "q": evil}).text
    assert "<script>alert(1)" not in html
    assert '"><script>' not in html
