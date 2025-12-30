from __future__ import annotations
import docker
from docker import DockerClient


def get_client() -> DockerClient:
    """
    Create Docker client using local environment (unix socket on Linux).
    """
    return docker.from_env()
