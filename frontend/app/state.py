"""
Container state interpretation: which containers need attention and how to
describe exit codes and ports. Pure functions, easy to unit test.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

Container = Dict[str, Any]

# Exit codes that mean "stopped normally": 0 = success, 143 = 128 + SIGTERM
# (what `docker stop` sends). Everything else on a stopped container is
# treated as a failure.
NORMAL_EXIT_CODES = {0, 143}

# A container restarted this many times by its restart policy is probably
# crash-looping.
RESTART_WARN_THRESHOLD = 3

EXIT_CODE_MEANINGS = {
    0: "success",
    1: "application error",
    2: "misuse of shell command",
    125: "docker run failed",
    126: "command cannot be executed",
    127: "command not found",
    130: "interrupted (SIGINT)",
    134: "aborted (SIGABRT)",
    137: "killed (SIGKILL): docker kill, stop timeout or out of memory",
    139: "segmentation fault (SIGSEGV)",
    143: "terminated (SIGTERM): normal docker stop",
}

STOPPED_STATES = {"exited", "dead"}

# Characters of healthcheck output shown in the "Needs attention" block (the
# container page shows the full stored output)
HEALTH_SUMMARY_CHARS = 160


def exit_code_meaning(code: Optional[int]) -> str:
    """Short explanation of an exit code. Codes above 128 mean "killed by signal (code - 128)"."""
    if code is None:
        return "—"
    if code in EXIT_CODE_MEANINGS:
        return EXIT_CODE_MEANINGS[code]
    if code > 128:
        return f"killed by signal {code - 128}"
    return "application-specific error"


def attention_reasons(c: Container) -> List[str]:
    """Human-readable reasons why a container needs attention (empty = fine)."""
    reasons: List[str] = []
    if c.get("health") == "unhealthy":
        streak = c.get("health_failing_streak") or 0
        reasons.append(
            f"healthcheck failing ({streak} times in a row)" if streak > 1 else "healthcheck failing"
        )
    if c.get("status") == "restarting":
        reasons.append("restarting")
    if c.get("status") == "dead":
        reasons.append("dead")
    if c.get("oom_killed"):
        reasons.append("killed by OOM (out of memory)")
    code = c.get("exit_code")
    if c.get("status") in STOPPED_STATES and code is not None and code not in NORMAL_EXIT_CODES:
        reasons.append(f"exited with code {code} ({exit_code_meaning(code)})")
    if (c.get("restart_count") or 0) >= RESTART_WARN_THRESHOLD:
        reasons.append(f"restarted {c['restart_count']} times")
    return reasons


def health_summary(c: Container) -> Optional[str]:
    """
    First line of the newest healthcheck output of an unhealthy container, shortened:
    it usually says why the check fails ("connection refused", an HTTP status).
    None when the container is not unhealthy or the check printed nothing.
    """
    if c.get("health") != "unhealthy":
        return None
    log = c.get("health_log") or []
    if not log:
        return None
    lines = [line.strip() for line in (log[0].get("output") or "").splitlines() if line.strip()]
    if not lines:
        return None
    text = lines[0]
    if len(text) > HEALTH_SUMMARY_CHARS or len(lines) > 1:
        text = text[:HEALTH_SUMMARY_CHARS].rstrip() + " …"
    return text


def display_ports(ports: List[Dict[str, Any]], request_host: str) -> List[Dict[str, Any]]:
    """
    Collapse IPv4/IPv6 duplicates (0.0.0.0 and :: for the same port) and add
    a link for TCP ports. Wildcard and loopback bindings link to the host
    the dashboard was opened with.
    """
    seen = set()
    result = []
    for p in ports:
        key = (p["host_port"], p["container_port"], p["protocol"])
        if key in seen:
            continue
        seen.add(key)
        host_ip = p.get("host_ip") or ""
        # Only compared, never bound to (bandit S104 is a false positive here)
        wildcard = host_ip in {"", "0.0.0.0", "::"}  # noqa: S104
        loopback = host_ip in {"127.0.0.1", "::1"}
        link_host = request_host if (wildcard or loopback) else host_ip
        if ":" in link_host:
            link_host = f"[{link_host}]"  # IPv6 literal in a URL
        # A link for the user's browser to another container's port. The dashboard does not
        # connect to it and cannot know whether that service speaks HTTP or HTTPS; local
        # services are usually plain HTTP (SonarQube "use HTTPS" does not apply here).
        url = f"http://{link_host}:{p['host_port']}" if p["protocol"] == "tcp" else None  # NOSONAR
        result.append(
            {
                "label": f"{p['host_port']} → {p['container_port']}/{p['protocol']}",
                "bind": "all interfaces" if wildcard else host_ip,
                "url": url,
            }
        )
    return result
