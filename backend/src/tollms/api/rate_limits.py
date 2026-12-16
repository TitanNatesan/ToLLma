"""Per-principal fixed-window limits for high-risk authenticated endpoints.

Keyed by authenticated user id (not client IP). Denials are 429 with
``Retry-After``; Valkey outages fail CLOSED (503) via ``check_fixed_window``.
"""

from __future__ import annotations

from typing import Any

from tollms.core import rate_limit

HIGH_RISK_MAX = 20
MUTATION_MAX = 20
UPLOAD_MAX = 20
WINDOW_SECONDS = 60


def high_risk(scope: str) -> Any:
    """20 requests/min per principal for destructive/credential/approval ops."""
    return rate_limit.principal_limit(
        scope, max_attempts=HIGH_RISK_MAX, window_seconds=WINDOW_SECONDS)


def mutation(scope: str) -> Any:
    """20 requests/min per principal for config/content mutations."""
    return rate_limit.principal_limit(
        scope, max_attempts=MUTATION_MAX, window_seconds=WINDOW_SECONDS)


def upload(scope: str) -> Any:
    """20 uploads/min per principal for document ingestion."""
    return rate_limit.principal_limit(
        scope, max_attempts=UPLOAD_MAX, window_seconds=WINDOW_SECONDS)
