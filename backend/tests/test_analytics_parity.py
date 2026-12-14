"""DUP-06 option-A analytics byte-identity goldens.

Single code path per family lives in
``tollms.services.analytics.aggregations``; each family keeps its historical
cutoffs, digest shape and TZ policy so every response byte and cache key is
unchanged. These tests pin CURRENT helper behavior with hardcoded fixtures
(golden = current as of this commit; see NOTE below) — same inputs must keep
producing these exact outputs.

NOTE (golden = current): expected values below were captured from the present
implementation, not derived from an independent spec. If a helper output ever
differs, DO NOT adjust the fixture to force green — that would bless a
behavior change. Report ``file:line`` and STOP (byte-identity violated;
orchestrator routes to ``backend``).

Scope: pure functions only (fixed datetimes, no DB, no Valkey, no network).
Graphify index is stale; shapes confirmed via grep over the four delegating
call sites (api/analytics/service.py, api/analytics_api/service.py,
api/keys/analytics.py, api/orgs/analytics/service.py).

Families: gateway (trailing presets, raw TZ, full-hex digest), chat
(calendar presets, canonical TZ, [:16] digest), keys (UTC walls,
preset-driven granularity, full-hex digest), orgs (bucket-merge fold).
"""

import hashlib
import json
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from tollms.api.analytics.service import _digest as chat_digest
from tollms.api.analytics_api import service as gateway_service
from tollms.core.exceptions import ValidationError
from tollms.services.analytics import AnalyticsWindow, aggregations


def keys_digest(preset, end, key_id):
    """Retired ``api/keys/analytics._analytics_digest`` parts, now inline in
    ``analytics_api.service.key_compact`` — shared ``content_digest`` home."""
    return aggregations.content_digest([
        "key-analytics", preset,
        end.replace(second=0, microsecond=0).isoformat(),
        json.dumps({"key_id": str(key_id)}, sort_keys=True),
    ])

UTC = timezone.utc
NOW = datetime(2026, 3, 15, 12, 30, 45, tzinfo=UTC)


# --- gateway family: trailing presets, raw TZ, minute-floored full digest ----


def test_gateway_window_7d_golden() -> None:
    window = aggregations.resolve_window("7d", "UTC", now=NOW)
    assert window.start == datetime(2026, 3, 9, 0, 0, tzinfo=UTC)
    assert window.end == NOW
    assert window.prev_start == datetime(2026, 3, 2, 11, 29, 15, tzinfo=UTC)
    assert window.prev_end == datetime(2026, 3, 9, 0, 0, tzinfo=UTC)
    assert window.preset == "7d"
    assert window.timezone == "UTC"
    assert window.granularity == "day"


def test_gateway_window_24h_golden() -> None:
    window = aggregations.resolve_window("24h", "UTC", now=NOW)
    assert window.start == datetime(2026, 3, 14, 12, 30, 45, tzinfo=UTC)
    assert window.end == NOW
    assert window.prev_start == datetime(2026, 3, 13, 12, 30, 45, tzinfo=UTC)
    assert window.prev_end == window.start
    assert window.granularity == "hour"


def test_gateway_window_custom_golden() -> None:
    window = aggregations.resolve_window(
        "custom", "UTC", start=date(2026, 3, 1), end=date(2026, 3, 3), now=NOW
    )
    assert window.start == datetime(2026, 3, 1, 0, 0, tzinfo=UTC)
    assert window.end == datetime(2026, 3, 4, 0, 0, tzinfo=UTC)  # end inclusive
    assert window.prev_start == datetime(2026, 2, 26, 0, 0, tzinfo=UTC)
    assert window.prev_end == datetime(2026, 3, 1, 0, 0, tzinfo=UTC)
    assert window.preset == "custom"
    assert window.granularity == "day"


def test_gateway_preset_alias_and_default() -> None:
    aliased = aggregations.resolve_window("last_7d", "UTC", now=NOW)  # chat token
    native = aggregations.resolve_window("7d", "UTC", now=NOW)
    assert aliased.preset == "7d"
    assert (aliased.start, aliased.end) == (native.start, native.end)
    fallback = aggregations.resolve_window("bogus", "UTC", now=NOW)
    assert fallback.preset == "7d"  # unknown -> family default, never raise
    assert (fallback.start, fallback.end) == (native.start, native.end)


def test_gateway_window_custom_requires_bounds() -> None:
    with pytest.raises(ValidationError):
        aggregations.resolve_window("custom", "UTC", now=NOW)
    with pytest.raises(ValidationError):
        aggregations.resolve_window(
            "custom", "UTC", start=date(2026, 3, 3), end=date(2026, 3, 1), now=NOW
        )


# --- chat family: calendar presets, canonical TZ, [:16] digest ----------------


def test_chat_window_today_golden() -> None:
    start, end, prev_start, prev_end, preset, tzname = aggregations.resolve_chat_window(
        "today", "UTC", now=NOW
    )
    assert start == datetime(2026, 3, 15, 0, 0, tzinfo=UTC)
    assert end == NOW
    assert prev_start == datetime(2026, 3, 14, 11, 29, 15, tzinfo=UTC)
    assert prev_end == start
    assert preset == "today"
    assert tzname == "UTC"


def test_chat_window_yesterday_and_last_month_golden() -> None:
    start, end, prev_start, prev_end, preset, _tz = aggregations.resolve_chat_window(
        "yesterday", "UTC", now=NOW
    )
    assert (start, end) == (
        datetime(2026, 3, 14, 0, 0, tzinfo=UTC),
        datetime(2026, 3, 15, 0, 0, tzinfo=UTC),
    )
    assert (prev_start, prev_end) == (
        datetime(2026, 3, 13, 0, 0, tzinfo=UTC),
        datetime(2026, 3, 14, 0, 0, tzinfo=UTC),
    )
    assert preset == "yesterday"
    start, end, _ps, _pe, preset, _tz = aggregations.resolve_chat_window(
        "last_month", "UTC", now=NOW
    )
    assert (start, end) == (
        datetime(2026, 2, 1, 0, 0, tzinfo=UTC),
        datetime(2026, 3, 1, 0, 0, tzinfo=UTC),
    )
    assert preset == "last_month"


def test_chat_window_unknown_falls_back_to_this_month() -> None:
    start, end, _ps, _pe, preset, _tz = aggregations.resolve_chat_window(
        "bogus", "UTC", now=NOW
    )
    assert preset == "this_month"  # unknown -> default, never raise
    assert start == datetime(2026, 3, 1, 0, 0, tzinfo=UTC)
    assert end == NOW


def test_chat_window_custom_golden() -> None:
    start, end, _ps, _pe, preset, _tz = aggregations.resolve_chat_window(
        "custom", "UTC", start=date(2026, 3, 1), end=date(2026, 3, 3), now=NOW
    )
    assert (start, end) == (
        datetime(2026, 3, 1, 0, 0, tzinfo=UTC),
        datetime(2026, 3, 4, 0, 0, tzinfo=UTC),
    )
    assert preset == "custom"
    with pytest.raises(ValidationError):
        aggregations.resolve_chat_window(
            "custom", "UTC", start=date(2026, 3, 3), end=date(2026, 3, 1), now=NOW
        )


def test_chat_alias_7d_maps_to_last_7d() -> None:
    start, _end, _ps, _pe, preset, _tz = aggregations.resolve_chat_window(
        "7d", "UTC", now=NOW
    )
    assert preset == "last_7d"
    assert start == datetime(2026, 3, 9, 0, 0, tzinfo=UTC)


# --- TZ fork: gateway raw vs chat canonical -----------------------------------


def test_tz_canonical_fork() -> None:
    assert aggregations.canonical_tz("Asia/Calcutta") == "Asia/Kolkata"
    assert aggregations.canonical_tz("Europe/Kiev") == "Europe/Kyiv"
    assert aggregations.canonical_tz("America/Godthab") == "America/Nuuk"
    assert aggregations.canonical_tz("UTC") == "UTC"
    # Chat canonicalizes the stored name; gateway preserves the raw request name.
    _s, _e, _ps, _pe, _p, tzname = aggregations.resolve_chat_window(
        "today", "Asia/Calcutta", now=NOW
    )
    assert tzname == "Asia/Kolkata"
    gateway = aggregations.resolve_window("7d", "Asia/Calcutta", now=NOW)
    assert gateway.timezone == "Asia/Calcutta"
    assert aggregations._zone("Asia/Calcutta", canonicalize=True).key == "Asia/Kolkata"


def test_chat_calcutta_midnight_math_golden() -> None:
    start, _end, _ps, _pe, _p, _tz = aggregations.resolve_chat_window(
        "today", "Asia/Calcutta", now=NOW
    )
    # Local midnight 2026-03-15 Asia/Kolkata (+05:30, no DST) == 18:30Z prior day.
    assert start == datetime(2026, 3, 14, 18, 30, tzinfo=UTC)


def test_zone_unknown_falls_back_utc() -> None:
    assert aggregations._zone("UTC").key == "UTC"
    assert aggregations._zone("Bogus/Zone").key == "UTC"
    assert aggregations._zone("Bogus/Zone", canonicalize=True).key == "UTC"


# --- keys family: UTC walls, preset-driven granularity, full-hex digest ------


def test_keys_window_golden() -> None:
    start, end, granularity = aggregations.resolve_keys_window("today", now=NOW)
    assert (start, end, granularity) == (datetime(2026, 3, 15, 0, 0, tzinfo=UTC), NOW, "hour")
    start, end, granularity = aggregations.resolve_keys_window("last_7d", now=NOW)
    assert (start, end, granularity) == (datetime(2026, 3, 9, 0, 0, tzinfo=UTC), NOW, "day")
    start, end, granularity = aggregations.resolve_keys_window("last_30d", now=NOW)
    assert (start, end, granularity) == (datetime(2026, 2, 14, 0, 0, tzinfo=UTC), NOW, "day")
    start, end, granularity = aggregations.resolve_keys_window("this_month", now=NOW)
    assert (start, end, granularity) == (datetime(2026, 3, 1, 0, 0, tzinfo=UTC), NOW, "day")


def test_keys_window_rejects_unknown_and_custom() -> None:
    with pytest.raises(ValidationError):
        aggregations.resolve_keys_window("bogus", now=NOW)
    with pytest.raises(ValidationError):
        aggregations.resolve_keys_window("custom", now=NOW)


# --- granularity cutoffs per family (kept, not merged) ------------------------


def test_granularity_gateway_cutoffs() -> None:
    assert aggregations.pick_granularity_for("gateway", timedelta(days=2)) == "hour"
    assert aggregations.pick_granularity_for("gateway", timedelta(days=2, seconds=1)) == "day"
    assert aggregations.pick_granularity_for("gateway", timedelta(days=45)) == "day"
    assert aggregations.pick_granularity_for("gateway", timedelta(days=45, seconds=1)) == "week"
    assert aggregations.pick_granularity(timedelta(days=10)) == "day"  # alias


def test_granularity_chat_cutoffs() -> None:
    assert aggregations.pick_granularity_for("chat", timedelta(hours=48)) == "hour"
    assert aggregations.pick_granularity_for("chat", timedelta(hours=49)) == "day"
    assert aggregations.pick_granularity_for("chat", timedelta(days=120)) == "day"
    assert aggregations.pick_granularity_for("chat", timedelta(days=121)) == "week"
    assert aggregations.pick_granularity_for("chat", timedelta(days=400)) == "week"
    assert aggregations.pick_granularity_for("chat", timedelta(days=401)) == "month"


def test_granularity_keys_preset_driven() -> None:
    assert aggregations.pick_granularity_for("keys", timedelta(hours=1), preset="today") == "hour"
    assert aggregations.pick_granularity_for("keys", timedelta(days=300), preset="today") == "hour"
    assert aggregations.pick_granularity_for("keys", timedelta(hours=1), preset="last_7d") == "day"
    assert aggregations.pick_granularity_for("keys", timedelta(hours=1)) == "day"


# --- digests: full-hex vs [:16] truncation, minute floor, sort_keys -------------


def test_digest_empty_golden_and_truncation() -> None:
    # sha1("") — pins algorithm + "|" join + hex encoding with a hardcoded golden.
    assert aggregations.content_digest([]) == "da39a3ee5e6b4b0d3255bfef95601890afd80709"
    assert aggregations.content_digest([], truncate=16) == "da39a3ee5e6b4b0d"
    full = aggregations.content_digest(["platform", "7d"])
    assert len(full) == 40
    assert aggregations.content_digest(["platform", "7d"], truncate=16) == full[:16]


def test_gateway_digest_parts_minute_floor_and_sort_keys() -> None:
    end = datetime(2026, 3, 15, 12, 30, 45, 123456, tzinfo=UTC)
    parts = aggregations.gateway_digest_parts("platform", "7d", "UTC", end, {"b": 1, "a": 2})
    assert parts == [
        "platform",
        "7d",
        "UTC",
        "2026-03-15T12:30:00+00:00",  # floored to the minute
        '{"a": 2, "b": 1}',  # sort_keys pinned
    ]


def test_caller_digest_wiring() -> None:
    parts = ("summary", "last_7d", "2026-03-09T00:00:00+00:00", "UTC")
    assert chat_digest(*parts) == aggregations.content_digest(parts, truncate=16)
    assert len(chat_digest(*parts)) == 16  # chat stays [:16]
    key_id = uuid.UUID("12345678-1234-5678-1234-567812345678")
    end = datetime(2026, 3, 15, 12, 30, 45, tzinfo=UTC)
    assert keys_digest("last_7d", end, key_id) == keys_digest(
        "last_7d", end.replace(second=0, microsecond=0), key_id
    )  # minute floor
    assert len(keys_digest("last_7d", end, key_id)) == 40  # keys stays full-hex
    window = aggregations.resolve_window("7d", "UTC", now=NOW)
    gateway_digest = gateway_service._digest("platform", window, None)
    expected = aggregations.content_digest(
        aggregations.gateway_digest_parts("platform", "7d", "UTC", window.end, None)
    )
    assert gateway_digest == expected
    assert len(gateway_digest) == 40  # gateway stays full-hex
    assert hashlib.sha1(b"").hexdigest() == "da39a3ee5e6b4b0d3255bfef95601890afd80709"


# --- orgs family: shared bucket-merge fold -------------------------------------


def test_merge_daily_buckets_golden() -> None:
    in_rows = [
        (datetime(2026, 3, 10, 5, 0, tzinfo=UTC), 2, 100, Decimal("0.5")),
        (datetime(2026, 3, 11, 0, 0, tzinfo=UTC), None, None, None),
    ]
    api_rows = [
        (datetime(2026, 3, 10, 18, 30, tzinfo=UTC), 3, 200, Decimal("1.25")),
        ("2026-03-11", 1, 50, "0.1"),
    ]
    merged = aggregations.merge_daily_buckets(in_rows, api_rows)
    assert merged == {
        "2026-03-10": {"requests": 5, "tokens": 300, "cost": Decimal("1.75")},
        "2026-03-11": {"requests": 1, "tokens": 50, "cost": Decimal("0.1")},
    }


# --- shared shaping payloads --------------------------------------------------


def test_requests_payload_and_endpoint_rows_golden() -> None:
    current = {
        "total": 10, "success": 7, "failed": 2, "cancelled": 1, "timeout": 1, "retry": 2,
    }
    assert aggregations.requests_payload(current) == {
        "total": 10, "success": 7, "failed": 2, "cancelled": 1,
        "success_rate": 0.7, "error_rate": 0.3, "timeout": 1, "retry": 2,
    }
    zero = {"total": 0, "success": 0, "failed": 0, "cancelled": 0, "timeout": 0, "retry": 0}
    assert aggregations.requests_payload(zero)["success_rate"] == 0.0
    assert aggregations.requests_payload(zero)["error_rate"] == 0.0
    rows = [
        {"endpoint": "/v1/models", "requests": 2, "cost": Decimal("0.5")},
        {"endpoint": "/v1/chat", "requests": 8, "cost": Decimal("2.0")},
    ]
    shaped = aggregations.endpoint_rows(rows, 10)
    assert [(row["endpoint"], row["requests"], row["share"]) for row in shaped] == [
        ("/v1/chat", 8, 0.8),
        ("/v1/models", 2, 0.2),
    ]
    assert shaped[0]["spend"] == Decimal("2.0")
    assert len(aggregations.endpoint_rows(rows, 10, limit=1)) == 1
    assert aggregations.endpoint_rows([], 0) == []


def test_window_payload_shape() -> None:
    window = AnalyticsWindow(
        start=datetime(2026, 3, 9, 0, 0, tzinfo=UTC),
        end=NOW,
        prev_start=datetime(2026, 3, 2, 11, 29, 15, tzinfo=UTC),
        prev_end=datetime(2026, 3, 9, 0, 0, tzinfo=UTC),
        preset="7d",
        timezone="UTC",
        granularity="day",
    )
    assert aggregations.window_payload(window) == {
        "preset": "7d",
        "timezone": "UTC",
        "start": datetime(2026, 3, 9, 0, 0, tzinfo=UTC),
        "end": NOW,
        "prev_start": datetime(2026, 3, 2, 11, 29, 15, tzinfo=UTC),
        "prev_end": datetime(2026, 3, 9, 0, 0, tzinfo=UTC),
    }
