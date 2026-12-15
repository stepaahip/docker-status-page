"""Jinja2 environment and small formatting filters used by the templates."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlencode

from fastapi import Request
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape

from app import config
from app.events import describe_event
from app.logs import LINE_CHOICES
from app.state import attention_reasons, display_ports, exit_code_meaning, health_summary

TEMPLATES_DIR = Path(__file__).parent / "templates"
STATIC_DIR = Path(__file__).parent / "static"


def static_files_version(static_dir: Path = STATIC_DIR) -> str:
    """
    Short hash of the CSS and JavaScript files, added to their URLs as ?v=...
    Browsers cache these files; a new URL after any change (an upgrade, a local
    build) makes them load the new version instead of mixing new HTML with old CSS.
    """
    digest = hashlib.sha256()
    for path in sorted(static_dir.rglob("*")):
        if path.suffix in {".css", ".js"}:
            digest.update(path.relative_to(static_dir).as_posix().encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()[:10]


def parse_time(value: Optional[str]) -> Optional[datetime]:
    """
    Parse an ISO timestamp from Docker or the collector.
    Docker uses nanoseconds ("...45.123456789Z"), which Python cannot parse,
    so the fraction is cut to microseconds.
    """
    if not value:
        return None
    text = value.replace("Z", "+00:00")
    if "." in text:
        head, tail = text.split(".", 1)
        # tail = digits + timezone, e.g. "123456789+00:00" or "55740229-04:00"
        # (healthcheck times use the host's offset); only the leading digits are the fraction
        digits = tail[: len(tail) - len(tail.lstrip("0123456789"))]
        tz = tail[len(digits) :]
        text = f"{head}.{digits[:6]}{tz}"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def humanize_age(value: Optional[str], now: Optional[datetime] = None) -> str:
    """'2026-11-23T10:00:00Z' -> '3h 12m ago' style text ('4y 2mo ago' for old dates)."""
    moment = parse_time(value)
    if moment is None:
        return "—"
    now = now or datetime.now(timezone.utc)
    seconds = max(0, int((now - moment).total_seconds()))
    if seconds < 60:
        return f"{seconds}s ago"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m ago"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h {minutes}m ago"
    days, hours = divmod(hours, 24)
    if days < 30:
        return f"{days}d {hours}h ago"
    # Old dates (e.g. images): hours no longer matter, approximate months/years are easier to read
    if days < 365:
        return f"{days // 30}mo ago"
    years, rest = divmod(days, 365)
    months = rest // 30
    return f"{years}y {months}mo ago" if months else f"{years}y ago"


def format_bytes(value: Optional[int]) -> str:
    """1536 -> '1.5 KiB'; None -> '—'."""
    if value is None:
        return "—"
    size = float(value)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TiB"


def format_percent(value: Optional[float]) -> str:
    """12.345 -> '12.3%'; None -> '—' (unavailable is not 0%)."""
    if value is None:
        return "—"
    return f"{value:.1f}%"


def breakable(value: Optional[str]) -> Markup:
    """
    Allow line breaks only after "/" and ":" in long names such as
    "registry.example.com/team/app:1.2.3". The value is escaped first,
    then <wbr> (optional break) tags are added.
    """
    if not value:
        return Markup("—")
    # Safe: the value is escaped before Markup marks the result as HTML
    return Markup(str(escape(value)).replace("/", "/<wbr>").replace(":", ":<wbr>"))  # noqa: S704


def version_label(version: str) -> str:
    """
    "1.0.0" -> "v1.0.0" (also "1.0.0-3-gabc1234"); anything else as it is:
    "dev", or a bare commit hash like "189fd56" before the first release tag.
    """
    return f"v{version}" if re.match(r"\d+\.\d+\.\d+", version) else version


def url_with(request: Request, **changes: Optional[str]) -> str:
    """
    Current page URL with some query parameters changed, e.g.
    url_with(request, sort="cpu"). A value of None or "" removes the parameter.
    Used for sort headers and filter chips so other filters are kept.
    """
    params = dict(request.query_params)
    for key, value in changes.items():
        if value is None or value == "":
            params.pop(key, None)
        else:
            params[key] = value
    if not params:
        return request.url.path
    return f"{request.url.path}?{urlencode(params)}"


# Shared Jinja2 environment: globals are callable from every template,
# filters are used as {{ value | bytes }}
templates = Jinja2Templates(directory=TEMPLATES_DIR)
templates.env.globals["url_with"] = url_with
# Version shown in the page header (read from the environment set in the image)
templates.env.globals["build_info"] = config.get_build_info
templates.env.filters["version_label"] = version_label
# Project link in the footer and on the About page
templates.env.globals["project_url"] = config.PROJECT_URL
# Computed once at start: the files do not change while the dashboard runs
templates.env.globals["static_version"] = static_files_version()
templates.env.filters["breakable"] = breakable
templates.env.globals["attention_reasons"] = attention_reasons
templates.env.globals["health_summary"] = health_summary
templates.env.globals["describe_event"] = describe_event
templates.env.globals["display_ports"] = display_ports
templates.env.globals["log_line_choices"] = LINE_CHOICES
templates.env.filters["exit_meaning"] = exit_code_meaning
templates.env.filters["age"] = humanize_age
templates.env.filters["bytes"] = format_bytes
templates.env.filters["percent"] = format_percent
