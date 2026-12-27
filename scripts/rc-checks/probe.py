"""
Checks run inside the collector or frontend container by scripts/rc-checks.sh:
what can a process in this container do? Standard library only (the images have
nothing else), started with `docker exec -i CONTAINER python3 - ROLE < probe.py`.

Prints one line per check ("PASS ..." / "FAIL ...") and exits with 1 if any failed.
Requests that would change something are sent only for objects that do not exist
(an all-zero ID): even if the proxy let one through, Docker would answer 404.
"""

import http.client
import os
import socket
import stat
import sys

ROLE = sys.argv[1] if len(sys.argv) > 1 else "unknown"
NO_SUCH_ID = "0" * 64
failures = 0


def check(ok: bool, text: str) -> None:
    global failures
    print(f"{'PASS' if ok else 'FAIL'} {ROLE}: {text}")
    if not ok:
        failures += 1


def status_value(name: str) -> str:
    """A field of /proc/self/status, e.g. CapEff."""
    with open("/proc/self/status") as status:
        for line in status:
            if line.startswith(name + ":"):
                return line.split(":", 1)[1].strip()
    return ""


def can_connect(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=3):
            return True
    except OSError:
        return False


def proxy_status(method: str, path: str) -> int:
    """HTTP status of a request to the Docker API proxy (0 = no connection)."""
    try:
        conn = http.client.HTTPConnection("docker-proxy", 2375, timeout=5)
        conn.request(method, path)
        return conn.getresponse().status
    except OSError:
        return 0


def setuid_files() -> list:
    """setuid/setgid files on the root filesystem (other mounts are skipped)."""
    root_device = os.stat("/").st_dev
    found = []
    for directory, subdirs, files in os.walk("/"):
        # Stay on the root filesystem: no /proc, /sys, volumes, tmpfs
        subdirs[:] = [d for d in subdirs if os.lstat(os.path.join(directory, d)).st_dev == root_device]
        for name in files:
            path = os.path.join(directory, name)
            try:
                mode = os.lstat(path).st_mode
            except OSError:
                continue
            if stat.S_ISREG(mode) and mode & (stat.S_ISUID | stat.S_ISGID):
                found.append(path)
    return found


def cgroup_limit(name):
    """A limit of this container's cgroup (v2): a number as text, "max" = unlimited."""
    try:
        with open(f"/sys/fs/cgroup/{name}") as f:
            return f.read().strip()
    except OSError:
        return "max"


# --- Both services --------------------------------------------------------------------

check(os.getuid() != 0, f"runs as a non-root user (uid {os.getuid()})")
check(int(status_value("CapEff") or "1", 16) == 0, "has no Linux capabilities (CapEff = 0)")
check(status_value("NoNewPrivs") == "1", "cannot gain privileges (no_new_privs)")
try:
    with open("/rc-probe-write-test", "w"):
        pass
    os.remove("/rc-probe-write-test")
    check(False, "root filesystem is read-only")
except OSError:
    check(True, "root filesystem is read-only")
check(not os.path.exists("/var/run/docker.sock"), "has no Docker socket")
suid = setuid_files()
check(not suid, "has no setuid/setgid programs" + (f": {', '.join(suid[:5])}" if suid else ""))

for limit in ("memory.max", "pids.max"):
    check(cgroup_limit(limit) != "max", f"has a limit: {limit} = {cgroup_limit(limit)}")

# --- Per service ----------------------------------------------------------------------

if ROLE == "collector":
    check(not can_connect("1.1.1.1", 443), "has no internet access")
    check(proxy_status("GET", "/_ping") == 200, "reads Docker through the proxy (GET /_ping = 200)")
    for method, path in (
        ("POST", f"/containers/{NO_SUCH_ID}/stop"),
        ("POST", f"/containers/{NO_SUCH_ID}/exec"),
        ("DELETE", f"/containers/{NO_SUCH_ID}"),
        ("DELETE", f"/images/sha256:{NO_SUCH_ID}"),
        ("GET", "/info"),
    ):
        got = proxy_status(method, path)
        check(got == 403, f"proxy denies {method} {path.replace(NO_SUCH_ID, '<id>')} (got {got})")

elif ROLE == "frontend":
    check(proxy_status("GET", "/_ping") == 0, "cannot reach the Docker API proxy")
    database = "/data/docker_status.db"
    check(os.access(database, os.R_OK), "can read the database")
    try:
        with open(database, "ab"):
            pass
        check(False, "cannot write the database")
    except OSError:
        check(True, "cannot write the database")

sys.exit(1 if failures else 0)
