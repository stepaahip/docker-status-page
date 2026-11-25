"""Tests for image and volume collection (pure helpers + fake Docker API)."""

import pytest
from docker.errors import NotFound

from app import inventory


class FakeApi:
    def __init__(self, images=None, volumes=None, missing=()):
        self._images = images or []
        self._volumes = volumes
        self._missing = set(missing)
        self.inspected = []

    def images(self):
        return self._images

    def inspect_image(self, image_id):
        self.inspected.append(image_id)
        if image_id in self._missing:
            raise NotFound("gone")
        return {
            "Architecture": "arm64",
            "Os": "linux",
            "Config": {
                "Entrypoint": ["docker-entrypoint.sh"],
                "Cmd": ["nginx", "-g", "daemon off;"],
                "WorkingDir": "/app",
            },
        }

    def volumes(self):
        return self._volumes


class FakeClient:
    def __init__(self, **kwargs):
        self.api = FakeApi(**kwargs)


def test_collect_images_normalizes_fields():
    client = FakeClient(
        images=[
            {
                "Id": "sha256:a",
                "RepoTags": ["nginx:latest", "nginx:1.27"],
                "RepoDigests": ["nginx@sha256:x"],
                "Created": 0,
                "Size": -1,
                "Labels": {"maintainer": "me"},
            },
            {
                "Id": "sha256:b",
                "RepoTags": ["<none>:<none>"],
                "RepoDigests": ["<none>@<none>"],
                "Created": 1795489952,
                "Size": 500,
                "Labels": None,
            },
        ]
    )
    a, b = inventory.collect_images(client, known={})

    assert a.tags == ["nginx:1.27", "nginx:latest"]
    assert a.created_at is None and a.size_bytes is None  # 0 / -1 mean "unknown"
    assert a.labels == {"maintainer": "me"}
    assert (a.architecture, a.os) == ("arm64", "linux")
    # Shell-quoted, so arguments with spaces stay readable
    assert a.command == "docker-entrypoint.sh nginx -g 'daemon off;'"
    assert a.working_dir == "/app"
    assert a.dangling is False

    assert b.tags == [] and b.digests == [] and b.dangling is True
    assert b.created_at == "2026-11-24T03:12:32+00:00"
    assert b.size_bytes == 500


def test_known_images_are_not_inspected():
    client = FakeClient(images=[{"Id": "sha256:a"}, {"Id": "sha256:new"}])
    a, new = inventory.collect_images(client, known={"sha256:a": ("amd64", "linux", "run", "/")})
    assert client.api.inspected == ["sha256:new"]
    assert (a.architecture, a.command, a.working_dir) == ("amd64", "run", "/")


def test_image_removed_before_inspect_is_kept_without_platform():
    client = FakeClient(images=[{"Id": "sha256:a"}], missing={"sha256:a"})
    (image,) = inventory.collect_images(client, known={})
    assert (image.architecture, image.os, image.command) == (None, None, None)


def test_collect_volumes():
    anon = "a" * 64
    client = FakeClient(
        volumes={
            "Warnings": None,
            "Volumes": [
                {
                    "Name": "shop_db",
                    "Driver": "local",
                    "Scope": "local",
                    "CreatedAt": "2026-11-23T10:00:00Z",
                    "Labels": {"com.docker.compose.project": "shop"},
                    "Options": None,
                    "Mountpoint": "/var/lib/docker/x",
                },
                {"Name": anon, "Driver": "local", "Labels": None, "Options": {}},
                {"Name": "named", "Labels": {"com.docker.volume.anonymous": ""}},
            ],
        }
    )
    shop, anonymous, labelled = inventory.collect_volumes(client)

    assert shop.compose_project == "shop" and shop.anonymous is False
    assert not hasattr(shop, "mountpoint")
    assert anonymous.anonymous is True
    assert labelled.anonymous is True


def test_collect_volumes_empty_response():
    assert inventory.collect_volumes(FakeClient(volumes={"Volumes": None})) == []


@pytest.mark.parametrize(
    "options, expected",
    [
        (None, {}),
        ({"type": "nfs", "o": "addr=10.0.0.5,rw"}, {"type": "nfs", "o": "addr=10.0.0.5,rw"}),
        (
            {"type": "cifs", "o": "addr=nas,username=bob,password=s3cr3t,vers=3.0"},
            {"type": "cifs", "o": "addr=nas,username=bob,password=***,vers=3.0"},
        ),
        (
            {"device": "//nas/share", "o": "credentials=/root/.smb"},
            {"device": "//nas/share", "o": "credentials=***"},
        ),
        ({"secret_token": "abc"}, {"secret_token": "***"}),
    ],
)
def test_mask_options(options, expected):
    assert inventory.mask_options(options) == expected


class FakeDfClient:
    def __init__(self, df):
        self._df = df

    def df(self):
        return self._df


def test_fetch_disk_usage():
    usage = inventory.fetch_disk_usage(
        FakeDfClient(
            {
                "LayersSize": 3000,
                "Volumes": [
                    {"Name": "data", "UsageData": {"Size": 1024, "RefCount": 1}},
                    {"Name": "nfs", "UsageData": {"Size": -1, "RefCount": 0}},  # not measurable
                    {"Name": "broken"},
                ],
            }
        )
    )
    assert usage.volume_sizes == {"data": 1024, "nfs": None, "broken": None}
    assert usage.image_layers_bytes == 3000


def test_fetch_disk_usage_empty():
    usage = inventory.fetch_disk_usage(FakeDfClient({"Volumes": None}))
    assert usage.volume_sizes == {} and usage.image_layers_bytes is None
