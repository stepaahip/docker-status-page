"""Hiding secret-looking values (driver options are tested in test_inventory.py)."""

import pytest

from app import masking


@pytest.mark.parametrize(
    ("entry", "expected", "hidden"),
    [
        ("TZ=Europe/Kyiv", "TZ=Europe/Kyiv", False),
        ("PORT=8080", "PORT=8080", False),
        ("POSTGRES_PASSWORD=hunter2", "POSTGRES_PASSWORD=***", True),
        ("db_passwd=x", "db_passwd=***", True),
        ("GITHUB_TOKEN=ghp_abc", "GITHUB_TOKEN=***", True),
        ("API_KEY=abc", "API_KEY=***", True),
        ("AWS_SECRET_ACCESS_KEY=abc", "AWS_SECRET_ACCESS_KEY=***", True),
        ("BASIC_AUTH=user:pw", "BASIC_AUTH=***", True),
        ("SSH_PRIVATE=abc", "SSH_PRIVATE=***", True),
        ("REGISTRY_CREDENTIALS=abc", "REGISTRY_CREDENTIALS=***", True),
        # Credentials inside a URL, whatever the variable is called
        ("DATABASE_URL=postgres://app:pw@db:5432/app", "DATABASE_URL=postgres://***@db:5432/app", True),
        ("BROKER=amqp://guest@rabbit/", "BROKER=amqp://***@rabbit/", True),
        ("UPSTREAM=https://example.com/a@b", "UPSTREAM=https://example.com/a@b", False),  # @ after the host
        ("HOME=/home/app", "HOME=/home/app", False),
        # Nothing to hide
        ("PASSWORD=", "PASSWORD=", False),
        ("JUST_A_NAME", "JUST_A_NAME", False),
        ("VALUE=a=b", "VALUE=a=b", False),
    ],
)
def test_mask_env_entry(entry, expected, hidden):
    assert masking.mask_env_entry(entry) == (expected, hidden)


def test_mask_container_inspect_counts_and_copies():
    data = {"Id": "x", "Config": {"Env": ["TZ=UTC", "API_TOKEN=abc", "DSN=mysql://u:p@db/x"], "Image": "app"}}

    masked, count = masking.mask_container_inspect(data)

    assert count == 2
    assert masked["Config"]["Env"] == ["TZ=UTC", "API_TOKEN=***", "DSN=mysql://***@db/x"]
    assert masked["Config"]["Image"] == "app"
    assert data["Config"]["Env"][1] == "API_TOKEN=abc"  # the original is not changed


@pytest.mark.parametrize(
    "data",
    [{}, {"Config": None}, {"Config": {}}, {"Config": {"Env": None}}, {"Config": {"Env": "A=1"}}],
)
def test_mask_container_inspect_without_environment(data):
    assert masking.mask_container_inspect(data) == (data, 0)


def test_non_string_env_entries_are_kept():
    masked, count = masking.mask_container_inspect({"Config": {"Env": [None, "KEY=x"]}})
    assert masked["Config"]["Env"] == [None, "KEY=***"]
    assert count == 1
