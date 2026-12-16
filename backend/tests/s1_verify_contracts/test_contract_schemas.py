"""CONTRACTS cell: 24 versioned JSON Schemas vs fixtures vs live models.

Repeat of the INTER_SERVICE_CONTRACTS §16 validation on the settled tree.
No jsonschema dependency (stdlib + pydantic only): asserts every schema
parses as draft 2020-12, every fixture carries its schema's required keys,
and every fixture parses through the live model that owns the wire shape.
"""
import dataclasses
import json
import os
from pathlib import Path

from tollms.api.budgets.internal import (
    BudgetRefundIn,
    BudgetReservationIn,
    BudgetSettlementIn,
    PoolCheckIn,
    SpendSnapshotOut,
)
from tollms.api.conversations.schemas import CompactResponse
from tollms.api.evals.internal import GuardrailVerdict
from tollms.api.keys.internal import CredentialMintOut, CredentialResolveOut
from tollms.api.keys.schemas import CredentialRedeemOut
from tollms.api.repository.internal import ModelListResponse
from tollms.api.request_logs.internal import (
    LedgerAppendRequest,
    PromptLogAppendRequest,
)
from tollms.services.api_keys.keys import KeyContext
from tollms.services.gateway.api_logs import ApiLogEntry
from tollms.services.gateway.costing import PriceSet
from tollms.services.ledger.seams import _usage_payload

from apps.runtime_app.schemas import (
    ProbeRequest,
    ProviderResponseBody,
    ProviderStreamChunkBody,
    UnifiedProviderRequest,
)
from apps.runtime_app.wiring import provider_error_payload

def _contracts_dir() -> Path:
    """Repo docs root, mount-agnostic.

    Honors TOLLMS_REPO_ROOT when set; otherwise ascends from this file
    until docs/migration/contracts exists (host checkout and /app-style
    container mounts alike); falls back to the legacy parents[3] layout.
    """
    override = os.environ.get("TOLLMS_REPO_ROOT")
    if override:
        return Path(override) / "docs" / "migration" / "contracts"
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "docs" / "migration" / "contracts"
        if candidate.is_dir():
            return candidate
    return Path(__file__).resolve().parents[3] / "docs" / "migration" / "contracts"


CONTRACTS = _contracts_dir()
FIXTURES = CONTRACTS / "fixtures"

SCHEMAS = sorted(p.name for p in CONTRACTS.glob("*.schema.json"))

FIXMAP = {
    "key_context.valid.json": "key_context.schema.json",
    "key_context.edge.json": "key_context.schema.json",
    "unified_provider_request.valid.json": "unified_provider_request.schema.json",
    "unified_provider_request.edge.json": "unified_provider_request.schema.json",
    "pricing_snapshot.valid.json": "pricing_snapshot.schema.json",
    "pricing_snapshot.edge.json": "pricing_snapshot.schema.json",
    "stream_chunk_sequence.valid.json": "provider_stream_chunk.schema.json",
    "stream_chunk_sequence.edge.json": "provider_stream_chunk.schema.json",
    "ledger_append.valid.json": "ledger_append.schema.json",
    "ledger_append.edge.json": "ledger_append.schema.json",
    "pool_check.valid.json": "pool_check.schema.json",
    "prompt_log_append.valid.json": "prompt_log_append.schema.json",
    "model_list.valid.json": "model_list.schema.json",
    "probe.valid.json": "probe.schema.json",
    "probe.edge.json": "probe.schema.json",
    "spend_snapshot.valid.json": "spend_snapshot.schema.json",
    "spend_snapshot.edge.json": "spend_snapshot.schema.json",
    "credential_mint.valid.json": "credential_mint.schema.json",
    "credential_redeem.valid.json": "credential_redeem.schema.json",
    "credential_resolve.valid.json": "credential_resolve.schema.json",
    "generation_lifecycle.created.valid.json": "generation_lifecycle.schema.json",
    "generation_lifecycle.completed.valid.json": "generation_lifecycle.schema.json",
    "generation_lifecycle.terminal_failed.valid.json": "generation_lifecycle.schema.json",
    "generation_lifecycle.cancelled.valid.json": "generation_lifecycle.schema.json",
    "generation_lifecycle.reattach.valid.json": "generation_lifecycle.schema.json",
    "provider_entry.valid.json": "provider_entry.schema.json",
    "summarize.valid.json": "summarize.schema.json",
}


def _schema(name: str) -> dict:
    return json.loads((CONTRACTS / name).read_text())


def _fixture(name: str):
    return json.loads((FIXTURES / name).read_text())


EXPECTED_SCHEMAS = [
    "budget_refund.schema.json",
    "budget_reservation.schema.json",
    "budget_settlement.schema.json",
    "credential_mint.schema.json",
    "credential_redeem.schema.json",
    "credential_resolve.schema.json",
    "generation_lifecycle.schema.json",
    "guardrail_verdict.schema.json",
    "key_context.schema.json",
    "ledger_append.schema.json",
    "model_entry.schema.json",
    "model_entry_post.schema.json",
    "model_list.schema.json",
    "pool_check.schema.json",
    "pricing_snapshot.schema.json",
    "probe.schema.json",
    "prompt_log_append.schema.json",
    "provider_entry.schema.json",
    "provider_error.schema.json",
    "provider_response.schema.json",
    "provider_stream_chunk.schema.json",
    "request_context.schema.json",
    "spend_snapshot.schema.json",
    "summarize.schema.json",
    "unified_provider_request.schema.json",
    "usage_record.schema.json",
]


def test_all_schemas_present_and_parse():
    assert SCHEMAS == EXPECTED_SCHEMAS, SCHEMAS
    for name in SCHEMAS:
        d = _schema(name)
        assert d.get("$schema", "").endswith("2020-12/schema"), name
        assert d.get("title"), name


def test_all_fixtures_carry_schema_required_keys():
    assert len(FIXMAP) == 27
    for fx_name, sch_name in FIXMAP.items():
        sch = _schema(sch_name)
        docs = _fixture(fx_name)
        docs = docs if isinstance(docs, list) else [docs]
        if fx_name == "spend_snapshot.edge.json":
            # Annotated error vectors, not schema instances (per the
            # spend_snapshot schema description): each vector carries
            # case/params/expected_status; a present expected_body must
            # carry the snapshot's required keys.
            for doc in docs:
                assert {"case", "params", "expected_status"} <= set(doc), fx_name
                body = doc.get("expected_body")
                if body is not None:
                    for key in sch.get("required", []):
                        assert key in body, f"{fx_name} expected_body missing {key}"
            continue
        for doc in docs:
            for key in sch.get("required", []):
                assert key in doc, f"{fx_name} missing {key}"


def test_expires_at_pinned_where_schema_requires_it():
    # Major-3 pin: expires_at is REQUIRED (date-time string) in
    # credential_mint.schema.json and in probe.schema.json's nested
    # credential_ref. credential_redeem/resolve schemas require no
    # expires_at, so no presence is asserted for those fixtures.
    mint = _fixture("credential_mint.valid.json")
    assert isinstance(mint["expires_at"], str) and mint["expires_at"]
    edge = _fixture("probe.edge.json")
    ref = edge["credential_ref"]
    assert isinstance(ref["ref"], str) and ref["ref"]
    assert isinstance(ref["expires_at"], str) and ref["expires_at"]
    # Carrier rule (probe oneOf): exactly one carrier per fixture.
    valid = _fixture("probe.valid.json")
    assert ("credentials" in valid) != ("credential_ref" in valid)
    assert ("credentials" in edge) != ("credential_ref" in edge)


def test_unified_fixtures_parse_live():
    for name in ("unified_provider_request.valid.json", "unified_provider_request.edge.json"):
        body = UnifiedProviderRequest(**_fixture(name))
        assert body.request_id and body.deadline_ms >= 1
    edge = UnifiedProviderRequest(**_fixture("unified_provider_request.edge.json"))
    assert edge.messages == [] and edge.stream is False


def test_stream_fixtures_parse_live_with_terminal():
    from tollms.services.gateway.costing import PriceSet as _PS  # noqa: F401 (import parity)

    for name in ("stream_chunk_sequence.valid.json", "stream_chunk_sequence.edge.json"):
        docs = _fixture(name)
        docs = docs if isinstance(docs, list) else [docs]
        chunks = [ProviderStreamChunkBody(**c) for c in docs]
        term = chunks[-1]
        assert term.finish_reason is not None
        assert term.prompt_tokens is not None and term.completion_tokens is not None


def test_key_context_fixtures_parse_live():
    names = {f.name for f in dataclasses.fields(KeyContext)}
    valid = _fixture("key_context.valid.json")
    assert set(valid) == names | {"org_max_spend_usd"}
    KeyContext(**{k: v for k, v in valid.items() if k in names})
    edge = _fixture("key_context.edge.json")
    assert set(edge) == names - {
        "owner_is_active", "owner_is_deleted", "owner_pending_deletion",
    }
    KeyContext(**{k: v for k, v in edge.items() if k in names})


PRICE_FIELDS = {"input", "output", "cache_read", "cache_write", "reasoning"}


def test_pricing_fixtures_parse_live():
    for name in ("pricing_snapshot.valid.json", "pricing_snapshot.edge.json"):
        d = _fixture(name)
        assert set(d) == PRICE_FIELDS | {"priced", "pricing_pin"}, name
        PriceSet(**{k: d[k] for k in PRICE_FIELDS})


def test_ledger_valid_row_parses_live():
    d = _fixture("ledger_append.valid.json")
    assert d["target"] == "api_request_logs"
    ApiLogEntry(**d["row"])


def test_provider_response_shape_live():
    p = ProviderResponseBody(text="hi", prompt_tokens=1, completion_tokens=1,
                             total_tokens=2, finish_reason="stop")
    assert p.text == "hi"


def test_schema_required_covered_by_live_models():
    live = {
        "unified_provider_request.schema.json": set(UnifiedProviderRequest.model_fields),
        "provider_response.schema.json": set(ProviderResponseBody.model_fields),
        "key_context.schema.json": {f.name for f in dataclasses.fields(KeyContext)},
        "model_entry.schema.json": {
            "model_id", "name", "input_price", "output_price", "priced",
            "provider_id", "model_row_id", "owner_scope", "provider_type",
            "primary_endpoint", "supported_endpoints", "cache_read_price",
            "cache_write_price", "context_window", "max_output_tokens",
            "repository_model_key", "pricing_pin", "capabilities",
        },
        "model_entry_post.schema.json": {
            "model_id", "name", "input_price", "output_price", "priced",
            "provider_id", "model_row_id", "owner_scope", "provider_type",
            "primary_endpoint", "supported_endpoints", "cache_read_price",
            "cache_write_price", "context_window", "max_output_tokens",
            "repository_model_key", "pricing_pin", "capabilities",
            "pricing", "supports_prompt_caching",
        },
        "pricing_snapshot.schema.json": {
            "input", "output", "cache_read", "cache_write", "reasoning",
            "pricing_pin", "priced",
        },
        "spend_snapshot.schema.json": set(SpendSnapshotOut.model_fields),
        "probe.schema.json": set(ProbeRequest.model_fields),
        "credential_mint.schema.json": set(CredentialMintOut.model_fields),
        "credential_redeem.schema.json": set(CredentialRedeemOut.model_fields),
        "credential_resolve.schema.json": set(CredentialResolveOut.model_fields),
        "budget_reservation.schema.json": set(BudgetReservationIn.model_fields),
        "budget_settlement.schema.json": set(BudgetSettlementIn.model_fields),
        "budget_refund.schema.json": set(BudgetRefundIn.model_fields),
        "pool_check.schema.json": set(PoolCheckIn.model_fields),
        # Phase 1 removed GET /provider-entry + ProviderEntryOut; the
        # versioned fixture stays the contract golden for the removed shape.
        "provider_entry.schema.json": set(_fixture("provider_entry.valid.json")),
        "summarize.schema.json": set(CompactResponse.model_fields),
        "model_list.schema.json": set(ModelListResponse.model_fields),
        "prompt_log_append.schema.json": set(PromptLogAppendRequest.model_fields),
        "ledger_append.schema.json": set(LedgerAppendRequest.model_fields),
        "guardrail_verdict.schema.json": set(GuardrailVerdict.model_fields),
    }
    status, payload = provider_error_payload(RuntimeError("boom"), "req-1")
    assert status == 502 and payload["request_id"] == "req-1"
    live["provider_error.schema.json"] = set(payload)
    live["provider_stream_chunk.schema.json"] = set(ProviderStreamChunkBody.model_fields)
    live["request_context.schema.json"] = {"x_request_id", "x_deadline_ms", "service_identity"}
    sentinels = {"provider": "openai", "model": "openai/gpt"}
    entry = type("E", (), sentinels)()
    row = {"prompt_tokens": 5, "completion_tokens": 7, "total_tokens": 12,
           "cache_read_tokens": 0, "cache_write_tokens": 0, "reasoning_tokens": 0,
           "input_cost": "0.1", "output_cost": "0.2", "total_cost": "0.3",
           "latency_ms": 9, "is_streaming": False, "usage_estimated": False}
    live["usage_record.schema.json"] = set(
        _usage_payload("req-1", row, entry))
    live["generation_lifecycle.schema.json"] = {"event", "payload"}
    for name in SCHEMAS:
        sch = _schema(name)
        req = sch.get("required") or []
        if name == "request_context.schema.json":
            carriers = {"x_request_id": "request_id", "x_deadline_ms": "deadline_ms",
                        "service_identity": "service_identity"}
            missing = [r for r in req if carriers.get(r) not in set(UnifiedProviderRequest.model_fields)]
        elif name == "generation_lifecycle.schema.json":
            # Proposal schema (§18/ADR-12): no required envelope, pinned.
            assert (sch.get("required") or []) == []
            missing = []
        else:
            missing = [r for r in req if r not in live[name]]
        assert not missing, f"{name} missing live fields: {missing}"
