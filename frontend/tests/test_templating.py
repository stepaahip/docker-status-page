"""Tests for template formatting filters."""

from datetime import datetime, timezone

from app.templating import breakable, format_bytes, format_percent, humanize_age, parse_time

NOW = datetime(2026, 11, 23, 12, 0, 0, tzinfo=timezone.utc)


def test_parse_docker_nanoseconds():
    parsed = parse_time("2026-11-23T10:15:30.123456789Z")
    assert parsed == datetime(2026, 11, 23, 10, 15, 30, 123456, tzinfo=timezone.utc)


def test_parse_collector_timestamp():
    parsed = parse_time("2026-11-23T10:15:30.123456+00:00")
    assert parsed == datetime(2026, 11, 23, 10, 15, 30, 123456, tzinfo=timezone.utc)


def test_parse_nanoseconds_with_offset():
    # Healthcheck times from Docker carry the host's UTC offset
    assert parse_time("2026-11-23T08:15:30.55740229-04:00") == datetime(
        2026, 11, 23, 12, 15, 30, 557402, tzinfo=timezone.utc
    )
    assert parse_time("2026-11-23T14:15:30.5+02:00") == datetime(
        2026, 11, 23, 12, 15, 30, 500000, tzinfo=timezone.utc
    )


def test_parse_invalid_or_missing():
    assert parse_time(None) is None
    assert parse_time("") is None
    assert parse_time("not a date") is None


def test_humanize_age():
    assert humanize_age("2026-11-23T11:59:30Z", NOW) == "30s ago"
    assert humanize_age("2026-11-23T11:55:00Z", NOW) == "5m ago"
    assert humanize_age("2026-11-23T09:30:00Z", NOW) == "2h 30m ago"
    assert humanize_age("2026-11-20T10:00:00Z", NOW) == "3d 2h ago"
    assert humanize_age("2026-08-25T12:00:00Z", NOW) == "3mo ago"
    assert humanize_age("2025-11-23T12:00:00Z", NOW) == "1y ago"
    assert humanize_age("2022-09-01T12:00:00Z", NOW) == "4y 2mo ago"
    assert humanize_age(None, NOW) == "—"


def test_format_bytes():
    assert format_bytes(None) == "—"
    assert format_bytes(512) == "512 B"
    assert format_bytes(1536) == "1.5 KiB"
    assert format_bytes(50 * 1024 * 1024) == "50.0 MiB"
    assert format_bytes(3 * 1024**4) == "3.0 TiB"


def test_format_percent_none_is_not_zero():
    assert format_percent(None) == "—"
    assert format_percent(0.0) == "0.0%"
    assert format_percent(12.345) == "12.3%"


def test_breakable_escapes_and_adds_breaks():
    assert str(breakable("repo/app:1.0")) == "repo/<wbr>app:<wbr>1.0"
    assert str(breakable("<x>/y")) == "&lt;x&gt;/<wbr>y"
    assert str(breakable(None)) == "—"
