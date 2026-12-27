"""
Networks page logic: joins the collector's `networks` table with the
container rows.

- Containers are linked to networks by name (the container rows store
  network names). This also covers stopped containers, which have no
  endpoint (IP address) in the network.
- IP and MAC addresses come from the network's endpoints, which Docker
  keeps only for running containers.
- Names a container uses but that are not real networks (e.g. the
  `container:<id>` network mode) are listed too, without details.
"""

from __future__ import annotations

import ipaddress
import shlex
from typing import Any, Dict, List, Optional

from app.routes.common import words_match
from app.templating import parse_time

Network = Dict[str, Any]
Container = Dict[str, Any]

NETWORK_FILTERS = ("all", "used", "unused")
NETWORK_SORT_KEYS = ("name", "driver", "containers", "created")
NETWORKS_DESCENDING_BY_DEFAULT = {"containers", "created"}

# Docker's built-in networks: always present, cannot be removed
BUILTIN_NETWORKS = {"bridge", "host", "none"}
# Removes all custom networks no container uses (built-in ones are kept)
PRUNE_NETWORKS = "docker network prune"


def strip_prefix(address: Optional[str]) -> Optional[str]:
    """'172.18.0.2/16' -> '172.18.0.2' (endpoint addresses carry the prefix length)."""
    return address.split("/", 1)[0] if address else None


def subnet_details(subnet: Dict[str, Any]) -> Dict[str, Any]:
    """
    Add what can be calculated from the subnet itself: IP version, first and
    last usable address and the number of addresses. Invalid values are kept
    as they are (version None), not an error.
    """
    try:
        net = ipaddress.ip_network(subnet["subnet"], strict=False)
    except ValueError:
        return {**subnet, "version": None}
    if net.version == 4 and net.prefixlen <= 30:
        # Network and broadcast addresses cannot be given to containers
        first, last, usable = net.network_address + 1, net.broadcast_address - 1, net.num_addresses - 2
    elif net.version == 6 and net.prefixlen < 128:
        # IPv6 has no broadcast; the first address is the subnet itself
        first, last, usable = net.network_address + 1, net.broadcast_address, net.num_addresses - 1
    else:
        first, last, usable = net.network_address, net.broadcast_address, net.num_addresses
    return {
        **subnet,
        "version": net.version,
        "first": str(first),
        "last": str(last),
        # Exact when readable; IPv6 subnets are far too big for that (a /64 has 2^64 addresses)
        "usable": f"{usable:,}" if usable < 10_000_000 else f"≈ 2^{net.max_prefixlen - net.prefixlen}",
    }


def _placeholder(name: str) -> Network:
    """A name used by containers that is not in the networks table."""
    return {
        "id": None,
        "name": name,
        "driver": None,
        "scope": None,
        "created_at": None,
        "internal": False,
        "attachable": False,
        "ingress": False,
        "enable_ipv4": False,
        "enable_ipv6": False,
        "ipam_driver": None,
        "subnets": [],
        "options": {},
        "labels": {},
        "containers": [],
        "compose_project": None,
    }


def attach_network_usage(networks: List[Network], containers: List[Container]) -> List[Network]:
    """
    Return copies of the networks with extra keys:
    `members` ([{"container", "ipv4", "ipv6", "mac"}] sorted by container
    name; addresses are None for stopped containers), `running` (count),
    `builtin`, `remove_command` (None while in use or for built-in networks)
    and `subnets` with calculated address ranges.
    """
    by_name = {n["name"]: n for n in networks}
    for c in containers:
        for name in c.get("networks", []):
            if name not in by_name:
                by_name[name] = _placeholder(name)

    result = []
    for network in by_name.values():
        endpoints = {e["id"]: e for e in network["containers"]}
        members = []
        for c in containers:
            if network["name"] in c.get("networks", []):
                endpoint = endpoints.get(c["id"], {})
                members.append(
                    {
                        "container": c,
                        "ipv4": strip_prefix(endpoint.get("ipv4")),
                        "ipv6": strip_prefix(endpoint.get("ipv6")),
                        "mac": endpoint.get("mac"),
                    }
                )
        members.sort(key=lambda m: m["container"]["name"])
        builtin = network["name"] in BUILTIN_NETWORKS
        removable = network["id"] is not None and not members and not builtin
        result.append(
            {
                **network,
                "subnets": [subnet_details(s) for s in network["subnets"]],
                "members": members,
                "running": sum(1 for m in members if m["container"]["status"] == "running"),
                "builtin": builtin,
                "remove_command": f"docker network rm {shlex.quote(network['name'])}" if removable else None,
            }
        )
    return result


def find_network(networks: List[Network], name: str) -> Optional[Network]:
    return next((n for n in networks if n["name"] == name), None)


def filter_networks(networks: List[Network], state: str) -> List[Network]:
    if state == "used":
        return [n for n in networks if n["members"]]
    if state == "unused":
        return [n for n in networks if not n["members"]]
    return networks


def network_counts(networks: List[Network]) -> Dict[str, int]:
    return {s: len(filter_networks(networks, s)) for s in NETWORK_FILTERS}


def matches_network(network: Network, query: str) -> bool:
    """Search in name, ID, driver, subnets, gateways, Compose project, labels, containers and IPs."""
    parts = [
        network["name"],
        network.get("id") or "",
        network.get("driver") or "",
        network.get("compose_project") or "",
    ]
    for s in network["subnets"]:
        parts += [s["subnet"], s.get("gateway") or "", s.get("ip_range") or ""]
    for key, value in network["labels"].items():
        parts += [key, value, f"{key}={value}"]
    for m in network["members"]:
        parts += [m["container"]["name"], m["ipv4"] or "", m["ipv6"] or ""]
    return words_match("\n".join(parts), query)


def sort_networks(networks: List[Network], key: str, descending: bool) -> List[Network]:
    """Sort by a column; unknown values (None) always go last."""

    def value(n: Network) -> Any:
        if key == "driver":
            return n.get("driver")
        if key == "containers":
            return len(n["members"])
        if key == "created":
            # Creation times carry the host's UTC offset: compare real moments, not text
            return parse_time(n.get("created_at"))
        return n["name"].lower()

    known = [n for n in networks if value(n) is not None]
    unknown = [n for n in networks if value(n) is None]
    known.sort(key=value, reverse=descending)
    return known + sorted(unknown, key=lambda n: n["name"])


def container_addresses(networks: Optional[List[Network]], container: Container) -> Dict[str, Dict[str, Any]]:
    """For the container page: network name -> {"ipv4", "ipv6", "mac", "gateway"} of this container."""
    result: Dict[str, Dict[str, Any]] = {}
    for network in networks or []:
        if network["name"] not in container.get("networks", []):
            continue
        endpoint: Dict[str, Any] = next((e for e in network["containers"] if e["id"] == container["id"]), {})
        gateways = [s["gateway"] for s in network["subnets"] if s.get("gateway")]
        result[network["name"]] = {
            "ipv4": strip_prefix(endpoint.get("ipv4")),
            "ipv6": strip_prefix(endpoint.get("ipv6")),
            "mac": endpoint.get("mac"),
            "gateway": ", ".join(gateways) or None,
            "driver": network.get("driver"),
        }
    return result
