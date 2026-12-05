"""Host header check against DNS rebinding (TrustedHostMiddleware + DASHBOARD_ALLOWED_HOSTS)."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app import config
from app.main import app


@pytest.mark.parametrize("host", ["127.0.0.1:8000", "localhost:8000", "LOCALHOST", "[::1]:8000"])
def test_default_hosts_are_accepted(host):
    response = TestClient(app).get("/healthz", headers={"Host": host})
    assert response.status_code == 200


@pytest.mark.parametrize("host", ["evil.example", "rebind.evil.example:8000", "127.0.0.1.evil.example"])
def test_other_hosts_are_rejected(host):
    """A rebinding domain resolves to 127.0.0.1 but keeps its own name in the Host header."""
    client = TestClient(app)
    assert client.get("/healthz", headers={"Host": host}).status_code == 400
    # POST endpoints are protected too, even with the X-Requested-By header
    response = client.post("/refresh", headers={"Host": host, "X-Requested-By": "dashboard"})
    assert response.status_code == 400


def test_default_allowed_hosts(monkeypatch):
    monkeypatch.delenv("DASHBOARD_ALLOWED_HOSTS", raising=False)
    assert config.get_allowed_hosts() == ["127.0.0.1", "localhost", "[::1]"]


def test_allowed_hosts_from_environment(monkeypatch):
    monkeypatch.setenv("DASHBOARD_ALLOWED_HOSTS", " Status.Example.com, 192.168.1.10 ,,*.lan ")
    assert config.get_allowed_hosts() == ["status.example.com", "192.168.1.10", "*.lan"]


def test_empty_setting_means_default(monkeypatch):
    monkeypatch.setenv("DASHBOARD_ALLOWED_HOSTS", " , ")
    assert config.get_allowed_hosts() == ["127.0.0.1", "localhost", "[::1]"]


@pytest.mark.parametrize("value", ["exa*mple.com", "*example.com", "localhost:8000"])
def test_invalid_allowed_hosts_fail_clearly(monkeypatch, value):
    monkeypatch.setenv("DASHBOARD_ALLOWED_HOSTS", value)
    with pytest.raises(ValueError, match="DASHBOARD_ALLOWED_HOSTS"):
        config.get_allowed_hosts()


def test_configured_hosts_work_with_the_middleware(monkeypatch):
    """The parsed setting is accepted by Starlette and matches as documented."""
    monkeypatch.setenv("DASHBOARD_ALLOWED_HOSTS", "status.example.com,*.lan")
    small = FastAPI()
    small.add_middleware(TrustedHostMiddleware, allowed_hosts=config.get_allowed_hosts(), www_redirect=False)

    @small.get("/")
    def index() -> dict:
        return {"ok": True}

    client = TestClient(small)
    assert client.get("/", headers={"Host": "status.example.com"}).status_code == 200
    assert client.get("/", headers={"Host": "nas.lan:8000"}).status_code == 200
    assert client.get("/", headers={"Host": "127.0.0.1"}).status_code == 400
