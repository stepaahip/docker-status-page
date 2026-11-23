from __future__ import annotations

import docker
from docker import DockerClient

# The SDK keeps a pool of HTTP connections to the Docker socket. Parallel
# workers each need one, otherwise urllib3 warns and opens extra connections.
POOL_HEADROOM = 2


def get_client(max_workers: int = 1) -> DockerClient:
    """
    Create Docker client using local environment (unix socket on Linux).
    The connection pool is sized for `max_workers` parallel requests.
    """
    return docker.from_env(max_pool_size=max_workers + POOL_HEADROOM)
