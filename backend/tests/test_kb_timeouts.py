"""Outer deadlines on ingest/probe steps: expiry maps to fail-closed 503.

Hermetic: slow coroutines only (fake slow clients), no DB, no network.
"""

import asyncio

import pytest

from tollms.api.kb import service as kb_service
from tollms.core.exceptions import ServiceUnavailableError


async def _slow() -> str:
    await asyncio.sleep(30)
    return "never"


async def _fast() -> str:
    return "ok"


def test_run_capped_passthrough() -> None:
    assert kb_service._run_capped(_fast(), 5.0, "probe") == "ok"


def test_run_capped_timeout_maps_503() -> None:
    with pytest.raises(ServiceUnavailableError) as exc:
        kb_service._run_capped(_slow(), 0.05, "retrieve-test probe")
    assert exc.value.status_code == 503
    assert "timed out" in str(exc.value)
