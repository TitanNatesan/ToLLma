"""Result types for the canonical accounting service."""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

# Legacy migration backfill namespace: reserved for migration-generated
# request_ids only (service/API reject caller-supplied ids using it).
RESERVED_BACKFILL_PREFIX = "legacy:canonical-backfill:v1:"

# Canonical request_id charset/length shared by the Rust ingress, internal
# header normalizer, and canonical accounting wire/service validation.
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


class _ResultMapping(Mapping[str, Any]):
    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)

    def __iter__(self):
        return iter(self.__dataclass_fields__)  # type: ignore[attr-defined]

    def __len__(self) -> int:
        return len(self.__dataclass_fields__)  # type: ignore[attr-defined]

    def to_dict(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in self.__dataclass_fields__}  # type: ignore[attr-defined]


@dataclass
class ReserveResult(_ResultMapping):
    hold_id: uuid.UUID | None
    status: str
    deduped: bool
    expires_at: datetime | None = None
    amount_micros: int = 0
    request_id: str = ""
    scope_type: str | None = None
    scope_id: uuid.UUID | None = None


@dataclass
class FinalizeResult(_ResultMapping):
    id: uuid.UUID | None
    ledger_id: uuid.UUID | None
    request_id: str
    status: str
    deduped: bool
    hold_id: uuid.UUID | None = None
    hold_status: str | None = None
    cost_micros: int | None = None
    projection_id: str | None = None
    projection_target: str | None = None
    source: str = "unknown"
    error: str | None = None


@dataclass
class SnapshotResult(_ResultMapping):
    scope_type: str
    scope_id: uuid.UUID
    spent_micros: int
    spent_usd: str
    ledger_micros: int
    open_holds_micros: int
    since: datetime | None = None
    until: datetime | None = None
    include_holds: bool = True
    request_count: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ExpireResult(_ResultMapping):
    expired: int
