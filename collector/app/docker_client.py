from __future__ import annotations

import docker
from docker import DockerClient

# The SDK keeps a pool of HTTP connections to the Docker socket. Each parallel
# worker needs its own connection, otherwise urllib3 warns ("connection pool
# is full") and opens throwaway ones. The headroom covers calls made from the
# main thread (container list, images, volumes, sizes) next to the workers.
POOL_HEADROOM = 2


def get_client(max_workers: int = 1) -> DockerClient:
    """
    Create a Docker client from the environment: DOCKER_HOST if set,
    otherwise the local unix socket /var/run/docker.sock.
    The connection pool is sized for `max_workers` parallel requests.
    """
    return docker.from_env(max_pool_size=max_workers + POOL_HEADROOM)
