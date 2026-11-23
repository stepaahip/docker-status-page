import pytest


@pytest.fixture(autouse=True)
def trigger_dir(tmp_path, monkeypatch):
    """Keep every test away from the real db/trigger directory."""
    path = tmp_path / "trigger"
    monkeypatch.setenv("DASHBOARD_TRIGGER_DIR", str(path))
    return path
