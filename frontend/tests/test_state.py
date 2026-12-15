"""Tests for container state interpretation."""

from app.state import attention_reasons, display_ports, exit_code_meaning, health_summary


def c(**kw):
    base = {"status": "running", "health": None, "exit_code": 0, "oom_killed": False, "restart_count": 0}
    base.update(kw)
    return base


def test_healthy_running_container_is_fine():
    assert attention_reasons(c(health="healthy")) == []


def test_normal_stops_are_fine():
    assert attention_reasons(c(status="exited", exit_code=0)) == []
    assert attention_reasons(c(status="exited", exit_code=143)) == []  # docker stop
    assert attention_reasons(c(status="created", exit_code=0)) == []


def test_problems_detected():
    assert attention_reasons(c(health="unhealthy")) == ["healthcheck failing"]
    assert attention_reasons(c(status="restarting")) == ["restarting"]
    assert attention_reasons(c(status="exited", exit_code=1)) == ["exited with code 1 (application error)"]
    assert "killed by OOM (out of memory)" in attention_reasons(
        c(status="exited", exit_code=137, oom_killed=True)
    )
    assert attention_reasons(c(restart_count=3)) == ["restarted 3 times"]
    assert attention_reasons(c(restart_count=2)) == []


def test_health_summary():
    log = [{"exit_code": 1, "output": "\n  connection refused  \n"}]
    assert health_summary(c(health="unhealthy", health_log=log)) == "connection refused"
    # Only for unhealthy containers, and only when the check printed something
    assert health_summary(c(health="healthy", health_log=log)) is None
    assert health_summary(c(health="unhealthy", health_log=[{"exit_code": 1, "output": ""}])) is None
    assert health_summary(c(health="unhealthy")) is None
    long = health_summary(c(health="unhealthy", health_log=[{"exit_code": 1, "output": "x" * 500}]))
    assert long == "x" * 160 + " …"


def test_exit_code_meaning():
    assert exit_code_meaning(None) == "—"
    assert exit_code_meaning(0) == "success"
    assert "SIGKILL" in exit_code_meaning(137)
    assert exit_code_meaning(129) == "killed by signal 1"
    assert exit_code_meaning(42) == "application-specific error"


def test_display_ports():
    ports = [
        {"container_port": 80, "protocol": "tcp", "host_ip": "0.0.0.0", "host_port": 8080},
        {"container_port": 80, "protocol": "tcp", "host_ip": "::", "host_port": 8080},
        {"container_port": 53, "protocol": "udp", "host_ip": "0.0.0.0", "host_port": 5353},
        {"container_port": 22, "protocol": "tcp", "host_ip": "10.0.0.5", "host_port": 2222},
    ]
    assert display_ports(ports, "myhost") == [
        {"label": "8080 → 80/tcp", "bind": "all interfaces", "url": "http://myhost:8080"},
        {"label": "5353 → 53/udp", "bind": "all interfaces", "url": None},
        {"label": "2222 → 22/tcp", "bind": "10.0.0.5", "url": "http://10.0.0.5:2222"},
    ]


def test_display_ports_ipv6_host():
    ports = [{"container_port": 80, "protocol": "tcp", "host_ip": "::1", "host_port": 80}]
    assert display_ports(ports, "::1")[0]["url"] == "http://[::1]:80"
