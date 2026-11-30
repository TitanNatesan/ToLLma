"""Chat analytics range request + resolution (services home).

Canonical home for ``RangeQuery`` / ``resolve_range`` (moved verbatim from
``api/analytics/service.py``): the API module keeps a thin
``AnalyticsRange``-building shim so existing importers keep working with
identical values. Resolution itself delegates to
``aggregations.resolve_chat_window`` — the single chat-window code path.
"""

from dataclasses import dataclass
from datetime import date, datetime

from tollms.services.analytics import aggregations


@dataclass
class RangeQuery:
    """Raw range request (preset + optional custom bounds + IANA timezone)."""

    preset: str = "this_month"
    timezone: str = "UTC"
    start: date | None = None
    end: date | None = None


@dataclass(frozen=True)
class ResolvedRange:
    """Resolved UTC window plus the equal-length preceding window.

    Services-level value (no API-schema dependency): attribute-compatible
    with ``AnalyticsRange`` (``preset`` / ``timezone`` / ``start`` / ``end`` /
    ``prev_start`` / ``prev_end``) so consumer mapping code is unchanged.
    """

    start: datetime
    end: datetime
    prev_start: datetime
    prev_end: datetime
    preset: str = "this_month"
    timezone: str = "UTC"


def resolve_range(q: RangeQuery, *, now: datetime | None = None) -> ResolvedRange:
    """Preset -> concrete UTC window + the equal-length preceding window."""
    start, end, prev_start, prev_end, preset, tzname = aggregations.resolve_chat_window(
        q.preset, q.timezone, q.start, q.end, now=now
    )
    return ResolvedRange(
        start=start, end=end, prev_start=prev_start, prev_end=prev_end,
        preset=preset, timezone=tzname,
    )
