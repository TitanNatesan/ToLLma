"""Real services-layer eval case executor.

Minimal ``input_ref`` contract (v1, documented and deterministic):

* ``input_ref`` is text (<=4096). If it parses as a JSON object, the
  target-specific fields below are read; otherwise it is treated as the
  target's natural scalar input (prompt text, query, or fixture id).
* ``prompt_log:<uuid>`` (or ``{"prompt_log_id": uuid}``) resolves an
  owner-scoped PromptLog body; zero-retention sealed rows fail closed with
  ``INVALID_INPUT`` (never inline bodies on zero-retention scopes).
* ``model_behavior``: text/JSON ``{prompt|input|messages}``; executing model
  is run ``model_id`` when set, else ``target_id`` resolved as a model
  UUID/label, else the scope's unique active chat model.
* ``prompt_version``: target is PromptVersion UUID; JSON ``{variables}`` (or
  a variable map) renders the immutable prompt; plain text supplies
  ``input``/``query`` variables. Model: run ``model_id`` -> version
  ``params.model_id`` -> unique scope chat model.
* ``agent_version``: target is AgentVersion UUID; text/JSON ``{input|prompt}``
  executes one agent run through the real bounded executor (instructions,
  prompt slots, tools, retrieval, accounting); run ``model_id`` overrides
  the version model when present.
* ``retrieval_quality`` / ``retrieval_config``: target is KB UUID; query is
  plain text, JSON ``{query|fixture_id, top_k, score_threshold, filters}``,
  or a ``fixtures.RETRIEVAL_FIXTURES`` id. ``expected`` may carry
  ``relevant_ids`` and/or ``metric`` (default ``recall@5`` for ``gte``);
  otherwise actual is the comma-joined ranked doc-id list.
* ``embedding_quality``: target is EmbeddingModel UUID/model_key; input is a
  retrieval fixture id or JSON ``{query, documents: {id: text} | [{id,
  text}], relevant_ids?}``. Actual is metric (``gte``/``metric``) or ranked
  ids joined; scoring uses existing ``embedding_eval`` metrics.
* ``ocr_quality``: platform resource; input is JSON carrying an OCR service
  document (``document`` or direct ``images_b64``/``data_b64`` fields). A
  bare fixture id has no document bytes and fails closed with
  ``TARGET_UNSUPPORTED`` (never fabricates a transcript). OCR bundle is
  scored with existing ``ocr_eval`` metrics.
* ``tool_execution``: target is Tool UUID; input is JSON args object (or
  ``{args: {...}}``). Real registry invocation (stored endpoint / MCP /
  approvals / SSRF / audit).
* ``guardrail``: target is GuardrailPolicy UUID; input is text or JSON
  ``{text}``; evaluates the real policy engine and returns effective action.

Scoring stays in ``metrics.score_case``: caller-supplied ``judge`` verdicts
are never synthesized; unknown/unresolvable targets return explicit
``TARGET_UNSUPPORTED``/``INVALID_INPUT`` per-case errors, never fabricated
success.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import math
import time
import uuid
from typing import Any, Callable

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from tollms.core.exceptions import ApplicationException
from tollms.models.agents import Agent, AgentVersion
from tollms.models.embedding_models import EmbeddingModel
from tollms.models.guardrail import GuardrailPolicy
from tollms.models.kb import KnowledgeBase
from tollms.models.prompt_logging import PromptLog
from tollms.models.prompts import PromptTemplate, PromptVersion
from tollms.models.provider import Provider
from tollms.models.registered_model import AIModel
from tollms.models.tools import Tool
from tollms.services.agents import executor as agent_executor
from tollms.services.agents import runtime as agent_runtime
from tollms.services.evals import embedding_eval as embedding_metrics
from tollms.services.evals import fixtures as eval_fixtures
from tollms.services.evals import ocr_eval as ocr_metrics
from tollms.services.evals.metrics import TARGET_TYPES
from tollms.services.evals.runner import CaseOutcome
from tollms.services.kb import runtime as kb_runtime
from tollms.services.prompts import execution as prompt_execution
from tollms.services.tools import registry as tool_registry

logger = logging.getLogger(__name__)

SUPPORTED_TARGET_TYPES = frozenset(TARGET_TYPES)

# Injectable test seams (production defaults are real engines above).
MODEL_CALL_FACTORY: Callable | None = None
TOOL_TRANSPORT: Any | None = None
QDRANT_STORE_FACTORY: Callable | None = None
EMBED_FN: Callable | None = None
OCR_CLIENT_FACTORY: Callable | None = None


def is_supported_target_type(target_type: str) -> bool:
    return target_type in SUPPORTED_TARGET_TYPES


def _run_async(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _parse_ref(raw: str) -> Any:
    text = (raw or "").strip()
    if text.startswith(("{", "[")):
        try:
            return json.loads(text)
        except ValueError:
            return raw
    return raw


def _coerce_json(value: Any) -> Any:
    if isinstance(value, (dict, list)) or value is None:
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def _actor_user_id(db: Session, ctx: dict) -> uuid.UUID | None:
    if ctx.get("owner_user_id") is not None:
        return ctx["owner_user_id"]
    if ctx.get("owner_org_id") is not None:
        from tollms.models.organization import Organization

        org = db.get(Organization, ctx["owner_org_id"])
        if org is not None:
            return org.root_user_id
    return None


def _resolve_model_row_by_target(
    db: Session, target_id: str, *, owner_user_id, owner_org_id,
):
    text = (target_id or "").strip()
    if not text:
        return None
    found = agent_runtime.resolve_model_identifier(
        db, text, owner_user_id=owner_user_id, owner_org_id=owner_org_id)
    if found is not None:
        return found
    # A UUID not resolved inside scope still resolves for owner checks.
    try:
        row = agent_runtime.resolve_model_row(
            db, uuid.UUID(text), owner_user_id=owner_user_id,
            owner_org_id=owner_org_id)
    except ValueError:
        row = None
    return row


def model_behavior_owner(db: Session, target_id: str) -> tuple | None:
    """Owner scope of a model_behavior target (UUID or unique model label)."""
    text = (target_id or "").strip()
    if not text:
        return None
    try:
        uid = uuid.UUID(text)
        model = db.get(AIModel, uid)
        providers = []
        if model is not None and not model.is_deleted:
            provider = db.get(Provider, model.provider_id)
            providers = [provider] if provider is not None and not provider.is_deleted else []
    except ValueError:
        try:
            providers = list(db.scalars(
                select(Provider).join(AIModel, AIModel.provider_id == Provider.id)
                .where(
                    Provider.is_deleted.is_(False),
                    AIModel.is_deleted.is_(False),
                    or_(AIModel.model_id == text, AIModel.name == text),
                )).unique())
        except Exception:
            logger.warning("eval executor: model owner lookup failed",
                           exc_info=True)
            return None
    if len(providers) != 1:
        return None
    provider = providers[0]
    if provider.org_id is not None:
        return None, provider.org_id
    return provider.user_id, None


def _resolve_eval_model(
    db: Session, ctx: dict, *, explicit_identifier: str | None = None,
    target_identifier: str | None = None,
):
    owner_user_id = ctx.get("owner_user_id")
    owner_org_id = ctx.get("owner_org_id")
    model_id = ctx.get("model_id")
    if model_id is not None:
        try:
            found = agent_runtime.resolve_model_row(
                db, model_id if isinstance(model_id, uuid.UUID)
                else uuid.UUID(str(model_id)),
                owner_user_id=owner_user_id, owner_org_id=owner_org_id)
        except (ValueError, TypeError):
            found = None
        if found is not None:
            return found
    if explicit_identifier:
        found = agent_runtime.resolve_model_identifier(
            db, explicit_identifier, owner_user_id=owner_user_id,
            owner_org_id=owner_org_id)
        if found is not None:
            return found
    if target_identifier:
        found = _resolve_model_row_by_target(
            db, target_identifier, owner_user_id=owner_user_id,
            owner_org_id=owner_org_id)
        if found is not None:
            return found
    try:
        conditions = [
            Provider.is_deleted.is_(False), Provider.is_active.is_(True),
            AIModel.is_deleted.is_(False), AIModel.is_active.is_(True),
            AIModel.supports_text.is_(True),
            AIModel.supports_embeddings.is_(False),
        ]
        if owner_org_id is not None:
            conditions.append(Provider.org_id == owner_org_id)
        elif owner_user_id is not None:
            conditions.append(and_(Provider.org_id.is_(None),
                                   Provider.user_id == owner_user_id))
        else:
            return None
        rows = list(db.execute(
            select(Provider, AIModel).join(
                AIModel, AIModel.provider_id == Provider.id)
            .where(*conditions).limit(2)))
        if len(rows) == 1:
            return rows[0][0], rows[0][1]
    except Exception:
        logger.warning("eval executor: unique model lookup failed",
                       exc_info=True)
    return None


def _credentials_for(provider: Provider) -> dict | None:
    from tollms.services.clients import provider_runtime as provider_runtime_client

    if not provider_runtime_client.offline():
        return None
    from tollms.services.provider_credentials import decrypted_credentials

    try:
        return decrypted_credentials(provider)
    except Exception:
        if MODEL_CALL_FACTORY is not None:
            return None
        raise


def build_model_call(provider: Provider, model: AIModel, credentials=None) -> Callable:
    """Optional test seam over the canonical provider-runtime model call."""
    factory = MODEL_CALL_FACTORY or agent_executor.build_gateway_model_call
    return factory(provider, model, credentials)


def _call_model(provider: Provider, model: AIModel,
                messages: list[dict]) -> tuple[str, dict]:
    call = build_model_call(provider, model, _credentials_for(provider))
    result = _run_async(call(messages))
    result = result or {}
    return str(result.get("text") or ""), dict(result)


def _prompt_log_text(db: Session, ctx: dict, log_id: str) -> str | None:
    try:
        row = db.get(PromptLog, uuid.UUID(str(log_id)))
    except (ValueError, TypeError):
        return None
    if row is None:
        return None
    if ctx.get("owner_org_id") is not None:
        if row.org_id != ctx["owner_org_id"]:
            return None
    elif row.user_id != ctx.get("owner_user_id"):
        return None
    cipher = row.output_cipher or row.input_cipher
    if not cipher:
        return None
    try:
        from tollms.core.crypto import decrypt

        return decrypt(cipher)
    except Exception:
        return None


def _resolve_pointer_text(db: Session, ctx: dict, raw: Any) -> tuple[str | None, str | None]:
    """Return (resolved_text, error_code). Non-pointer raw returns (None, None)."""
    parsed = _parse_ref(raw) if isinstance(raw, str) else raw
    if isinstance(parsed, str) and parsed.startswith("prompt_log:"):
        text = _prompt_log_text(db, ctx, parsed.split(":", 1)[1])
        return (text, None) if text is not None else (None, "INVALID_INPUT")
    if isinstance(parsed, dict) and parsed.get("prompt_log_id"):
        text = _prompt_log_text(db, ctx, str(parsed["prompt_log_id"]))
        return (text, None) if text is not None else (None, "INVALID_INPUT")
    if isinstance(parsed, str):
        try:
            uuid.UUID(parsed.strip())
        except ValueError:
            return None, None
        text = _prompt_log_text(db, ctx, parsed.strip())
        if text is not None:
            return text, None
    return None, None


def _extract_text(db: Session, ctx: dict, raw: str) -> tuple[str | None, str | None]:
    resolved, err = _resolve_pointer_text(db, ctx, raw)
    if err:
        return None, err
    if resolved is not None:
        return resolved, None
    parsed = _parse_ref(raw)
    if isinstance(parsed, dict):
        for key in ("prompt", "input", "text", "query", "message"):
            value = parsed.get(key)
            if isinstance(value, str):
                return value, None
        messages = parsed.get("messages")
        if isinstance(messages, list):
            parts = []
            for message in messages:
                if isinstance(message, dict) and isinstance(message.get("content"), str):
                    parts.append(message["content"])
            return "\n".join(parts), None
        return None, "INVALID_INPUT"
    if isinstance(parsed, list):
        return None, "INVALID_INPUT"
    return str(parsed), None


def _message_list(db: Session, ctx: dict, raw: str) -> tuple[list[dict] | None, str | None]:
    resolved, err = _resolve_pointer_text(db, ctx, raw)
    if err:
        return None, err
    if resolved is not None:
        return [{"role": "user", "content": resolved}], None
    parsed = _parse_ref(raw)
    if isinstance(parsed, dict):
        messages = parsed.get("messages")
        if isinstance(messages, list) and messages:
            out = []
            for m in messages:
                if not isinstance(m, dict):
                    return None, "INVALID_INPUT"
                role = str(m.get("role") or "user")
                content = m.get("content")
                if not isinstance(content, str):
                    content = "" if content is None else str(content)
                out.append({"role": role, "content": content})
            return out, None
        for key in ("prompt", "input", "text"):
            if isinstance(parsed.get(key), str):
                return [{"role": "user", "content": parsed[key]}], None
        return None, "INVALID_INPUT"
    if isinstance(parsed, list):
        return None, "INVALID_INPUT"
    return [{"role": "user", "content": str(parsed)}], None


def _target_owner_scope(db: Session, target_id: str) -> tuple | None:
    return model_behavior_owner(db, target_id)


def _case_model_behavior(db: Session, ctx: dict, target_id: str,
                         item: dict) -> CaseOutcome:
    messages, err = _message_list(db, ctx, item.get("input_ref") or "")
    if err:
        return CaseOutcome(error_code=err, error="invalid model_behavior input_ref")
    found = _resolve_eval_model(db, ctx, target_identifier=target_id)
    if found is None:
        return CaseOutcome(error_code="MODEL_NOT_FOUND",
                           error=f"model_behavior target {target_id!r} is not resolvable in scope")
    provider, model = found
    started = time.monotonic()
    text, outcome = _call_model(provider, model, messages or [])
    latency = (time.monotonic() - started) * 1000.0
    return CaseOutcome(
        actual=text, latency_ms=latency,
        detail={"model_id": str(getattr(model, "id", "")),
                "tokens": outcome.get("tokens")})


def _case_prompt_version(db: Session, ctx: dict, target_id: str,
                         item: dict) -> CaseOutcome:
    try:
        vid = uuid.UUID(str(target_id))
    except (ValueError, TypeError):
        return CaseOutcome(error_code="TARGET_UNSUPPORTED",
                           error="prompt_version target_id must be a UUID")
    version = db.get(PromptVersion, vid)
    if version is None:
        return CaseOutcome(error_code="TARGET_UNSUPPORTED",
                           error="prompt version not found")
    template = db.get(PromptTemplate, version.template_id)
    if template is None or template.is_deleted:
        return CaseOutcome(error_code="TARGET_UNSUPPORTED",
                           error="prompt template not found")
    raw = item.get("input_ref") or ""
    parsed = _parse_ref(raw)
    variables: dict[str, str] = {}
    explicit_model_id = None
    if isinstance(parsed, dict):
        if isinstance(parsed.get("variables"), dict):
            variables = {str(k): str(v) for k, v in parsed["variables"].items()}
        else:
            variables = {str(k): str(v) for k, v in parsed.items()
                         if k not in ("model_id",)}
        explicit_model_id = parsed.get("model_id")
    else:
        variables = {"input": str(parsed), "query": str(parsed)}
    try:
        rendered = prompt_execution.render_prompt_version(
            db, vid, variables)
    except Exception as exc:
        return CaseOutcome(error_code="TARGET_UNSUPPORTED",
                           error=f"prompt render failed: {exc}"[:500])
    if rendered.get("missing"):
        return CaseOutcome(
            error_code="INVALID_INPUT",
            error="missing prompt variables: " + ", ".join(rendered["missing"]))
    params = dict(version.params or {})
    model_ident = explicit_model_id or params.get("model_id") or params.get("model")
    found = _resolve_eval_model(
        db, ctx, explicit_identifier=str(model_ident) if model_ident else None)
    if found is None:
        return CaseOutcome(error_code="MODEL_REQUIRED",
                           error="prompt_version eval requires a resolvable model")
    provider, model = found
    messages: list[dict] = []
    if rendered.get("system_text"):
        messages.append({"role": "system", "content": rendered["system_text"]})
    messages.append({"role": "user", "content": rendered.get("user_text") or ""})
    started = time.monotonic()
    text, outcome = _call_model(provider, model, messages)
    return CaseOutcome(
        actual=text, latency_ms=(time.monotonic() - started) * 1000.0,
        detail={"prompt_version_id": str(vid),
                "prompt_log_id": None,
                "tokens": outcome.get("tokens")})


def _case_agent_version(db: Session, ctx: dict, target_id: str,
                        item: dict) -> CaseOutcome:
    try:
        vid = uuid.UUID(str(target_id))
    except (ValueError, TypeError):
        return CaseOutcome(error_code="TARGET_UNSUPPORTED",
                           error="agent_version target_id must be a UUID")
    version_orm = db.get(AgentVersion, vid)
    if version_orm is None:
        return CaseOutcome(error_code="TARGET_UNSUPPORTED",
                           error="agent version not found")
    agent = db.get(Agent, version_orm.agent_id)
    if agent is None or agent.is_deleted:
        return CaseOutcome(error_code="TARGET_UNSUPPORTED",
                           error="agent not found")
    input_text, err = _extract_text(db, ctx, item.get("input_ref") or "")
    if err:
        return CaseOutcome(error_code=err, error="invalid agent_version input_ref")
    actor = _actor_user_id(db, ctx)
    if actor is None:
        return CaseOutcome(error_code="TARGET_UNSUPPORTED",
                           error="eval run has no resolvable executing user")
    version = {
        "id": version_orm.id, "agent_id": version_orm.agent_id,
        "version_no": version_orm.version_no,
        "instructions": version_orm.instructions,
        "model_config": dict(version_orm.model_config or {}),
        "memory_config": dict(version_orm.memory_config or {}),
        "execution_limits": dict(version_orm.execution_limits or {}),
        "status": version_orm.status,
    }
    found = None
    if ctx.get("model_id") is not None:
        try:
            found = agent_runtime.resolve_model_row(
                db, ctx["model_id"], owner_user_id=ctx.get("owner_user_id"),
                owner_org_id=ctx.get("owner_org_id"))
        except Exception:
            found = None
    if found is None:
        try:
            found = agent_runtime.resolve_provider_model(
                db, version, actor, ctx.get("owner_org_id"))
        except Exception as exc:
            return CaseOutcome(error_code="MODEL_REQUIRED",
                               error=f"agent model unavailable: {exc}"[:500])
    provider, model = found
    acct = agent_runtime.accounting_context(provider, model)
    base_model_call = build_model_call(
        provider, model, _credentials_for(provider))
    captured = {"text": ""}

    async def _capturing_model(messages, tools=None):
        outcome = await base_model_call(messages, tools)
        result = outcome or {}
        captured["text"] = str(result.get("text") or "")
        return result

    try:
        tool_call = agent_runtime.default_tool_call_builder(db, {
            "initiated_by_user_id": actor,
            "owner_org_id": ctx.get("owner_org_id"),
            "agent_version_id": vid,
        }, version)
    except Exception:
        tool_call = None
    retrieval_meta = None
    try:
        retrieval_engine = __import__(
            "tollms.services.agents.retrieval", fromlist=["resolve_agent_retrieval"])
        pins = retrieval_engine.resolve_agent_retrieval(db, vid).get("kb_pins") or []
        if pins:
            retrieval_meta = kb_runtime.retrieve_and_assemble_for_agent(
                db, vid, input_text, actor_user_id=actor,
                trace_id=f"tr_eval_{ctx['run_id']}_{uuid.uuid4().hex[:8]}")
    except Exception:
        retrieval_meta = None
    try:
        memory_hook = agent_runtime.default_memory_hook(
            db, {
                "agent_id": agent.id,
                "agent_version_id": vid,
                "owner_user_id": ctx.get("owner_user_id"),
                "owner_org_id": ctx.get("owner_org_id"),
                "initiated_by_user_id": actor,
            }, version)
    except Exception:
        memory_hook = None
    started = time.monotonic()
    run, _ = agent_executor.create_run(
        db, agent_id=agent.id, agent_version_id=vid,
        owner_user_id=ctx.get("owner_user_id"),
        owner_org_id=ctx.get("owner_org_id"),
        initiated_by_user_id=actor,
        trace_id=f"tr_eval_{uuid.uuid4().hex[:20]}",
        idempotency_key=f"eval:{ctx['run_id']}:{item.get('id')}:{uuid.uuid4().hex}",
        input_text=input_text,
    )
    finished = agent_executor.run_loop(
        db, run["id"], input_text,
        model_call=_capturing_model, tool_call=tool_call,
        retrieval=retrieval_meta if retrieval_meta and (
            retrieval_meta.get("refs") or retrieval_meta.get("chunks")
            or retrieval_meta.get("errors")) else None,
        memory_hook=memory_hook,
        accounting_context=acct,
    )
    latency = (time.monotonic() - started) * 1000.0
    if finished is None:
        return CaseOutcome(error_code="AGENT_FAILED",
                           error="agent run disappeared", trace_id=run["trace_id"])
    if finished["status"] == "awaiting_approval":
        agent_executor.cancel_run(db, run["id"])
        return CaseOutcome(error_code="APPROVAL_REQUIRED",
                           error="agent tool call requires human approval",
                           trace_id=run["trace_id"])
    if finished["status"] != "succeeded":
        return CaseOutcome(
            error_code=finished.get("error_code") or "AGENT_FAILED",
            error=finished.get("last_error") or "agent run failed",
            trace_id=run["trace_id"], latency_ms=latency)
    prompt_log_id = None
    try:
        row = db.execute(
            agent_executor.text(
                "SELECT prompt_log_id FROM agent_steps WHERE run_id = :run "
                "AND kind = 'llm' AND prompt_log_id IS NOT NULL "
                "ORDER BY seq DESC LIMIT 1"), {"run": run["id"]}).first()
        prompt_log_id = row[0] if row else None
    except Exception:
        prompt_log_id = None
    return CaseOutcome(
        actual=captured["text"], latency_ms=latency,
        trace_id=run["trace_id"], prompt_log_id=prompt_log_id,
        detail={"agent_run_id": str(run["id"])})


def _ranked_metrics_actual(
    expected: dict, ranked_ids: list[str], relevant_ids: list[str],
    metrics: dict[str, Any], parsed: dict | None,
) -> Any:
    parsed = parsed or {}
    metric_name = (expected.get("metric") or parsed.get("metric"))
    if metric_name:
        return metrics.get(str(metric_name), 0.0)
    if expected.get("match") == "gte":
        return metrics.get("recall@5", 0.0)
    return ",".join(ranked_ids)


def _case_retrieval_quality(
    db: Session, ctx: dict, target_id: str, item: dict,
) -> CaseOutcome:
    try:
        kb_id = uuid.UUID(str(target_id))
    except (ValueError, TypeError):
        return CaseOutcome(error_code="TARGET_UNSUPPORTED",
                           error="retrieval target_id must be a KB UUID")
    kb = db.get(KnowledgeBase, kb_id)
    if kb is None or kb.is_deleted:
        return CaseOutcome(error_code="TARGET_UNSUPPORTED",
                           error="knowledge base not found")
    raw = item.get("input_ref") or ""
    parsed = _parse_ref(raw)
    fixture = None
    query = None
    top_k = None
    threshold = None
    filters = None
    if isinstance(parsed, dict):
        fixture_ref = parsed.get("fixture_id")
        query = parsed.get("query") or parsed.get("input") or parsed.get("text")
        if query is None and fixture_ref:
            try:
                fixture = eval_fixtures.retrieval_fixture(str(fixture_ref))
            except KeyError:
                return CaseOutcome(error_code="INVALID_INPUT",
                                   error="unknown retrieval fixture")
            query = fixture["query"]
        top_k = parsed.get("top_k")
        threshold = parsed.get("score_threshold")
        filters = parsed.get("filters") if isinstance(parsed.get("filters"), dict) else None
    else:
        text = str(parsed or "").strip()
        try:
            fixture = eval_fixtures.retrieval_fixture(text)
            query = fixture["query"]
        except KeyError:
            query = text
    if not query:
        return CaseOutcome(error_code="INVALID_INPUT",
                           error="retrieval query is required")
    actor = _actor_user_id(db, ctx)
    try:
        store = (QDRANT_STORE_FACTORY() if QDRANT_STORE_FACTORY is not None
                 else kb_runtime.default_qdrant_store())
        out = kb_runtime.retrieve_kb(
            db, kb, str(query), user_id=actor, top_k=int(top_k) if top_k else None,
            score_threshold=float(threshold) if threshold is not None else None,
            filters=filters, store=store)
    except Exception as exc:
        return CaseOutcome(error_code="RETRIEVAL_ERROR",
                           error=str(exc)[:500])
    doc_ranked: list[str] = []
    chunk_ranked: list[str] = []
    for cite in out.get("citations") or []:
        doc_id = str(cite.get("doc_id") or "")
        chunk_id = str(cite.get("chunk_id") or "")
        if doc_id and doc_id not in doc_ranked:
            doc_ranked.append(doc_id)
        if chunk_id and chunk_id not in chunk_ranked:
            chunk_ranked.append(chunk_id)
    expected = item.get("expected") or {}
    relevant_ids = list(fixture["relevant_ids"]) if fixture else list(
        expected.get("relevant_ids") or [])
    relevant_set = set(relevant_ids)
    use_chunks = bool(relevant_set & set(chunk_ranked)) and not bool(
        relevant_set & set(doc_ranked))
    if not relevant_ids:
        expected_val = str(expected.get("value") or "")
        use_chunks = (expected_val in set(chunk_ranked)
                      and expected_val not in set(doc_ranked))
    ranked = chunk_ranked if use_chunks and chunk_ranked else doc_ranked
    if not ranked:
        ranked = chunk_ranked
    metrics = embedding_metrics.evaluate_retrieval_case(
        ranked, relevant_ids, latency_ms=out.get("latency_ms")) if relevant_ids else {}
    actual = _ranked_metrics_actual(
        expected, ranked, relevant_ids, metrics,
        parsed if isinstance(parsed, dict) else None)
    return CaseOutcome(
        actual=actual, latency_ms=out.get("latency_ms"),
        detail={"ranked_ids": ranked, "doc_ids": doc_ranked,
                "chunk_ids": chunk_ranked, "metrics": metrics,
                "refs_only": bool(out.get("refs_only"))})


def _embed_texts(db: Session | None, model: Any, texts: list[str], *,
                 kind: str) -> list[list[float]]:
    if EMBED_FN is not None:
        result = EMBED_FN(model, list(texts), kind=kind)
        if asyncio.iscoroutine(result):
            return _run_async(result)
        return result
    return kb_runtime.embed_texts_for_model(db, model, list(texts), kind=kind)


def _cosine(a: list[float], b: list[float], metric: str = "cosine") -> float:
    if not a or not b:
        return 0.0
    if metric == "dot":
        return float(sum(x * y for x, y in zip(a, b)))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return float(sum(x * y for x, y in zip(a, b)) / (na * nb))


def _case_embedding_quality(
    db: Session, ctx: dict, target_id: str, item: dict,
) -> CaseOutcome:
    try:
        model = db.get(EmbeddingModel, uuid.UUID(str(target_id)))
    except (ValueError, TypeError):
        model = db.scalar(select(EmbeddingModel).where(
            EmbeddingModel.model_key == str(target_id)))
    if model is None or not model.is_active or model.dimensions is None:
        return CaseOutcome(error_code="TARGET_UNSUPPORTED",
                           error="embedding model not found or not servable")
    raw = item.get("input_ref") or ""
    parsed = _parse_ref(raw)
    fixture = None
    query = None
    documents: list[tuple[str, str]] = []
    relevant_ids: list[str] = []
    if isinstance(parsed, dict):
        query = parsed.get("query") or parsed.get("input") or parsed.get("text")
        docs = parsed.get("documents") or parsed.get("corpus")
        if isinstance(docs, dict):
            documents = [(str(k), str(v)) for k, v in docs.items()]
        elif isinstance(docs, list):
            for idx, entry in enumerate(docs):
                if isinstance(entry, dict):
                    documents.append((str(entry.get("id") or idx),
                                      str(entry.get("text") or "")))
                else:
                    documents.append((str(idx), str(entry)))
        relevant_ids = list(parsed.get("relevant_ids") or [])
        fixture_ref = parsed.get("fixture_id")
    else:
        fixture_ref = str(parsed or "").strip()
        query = None
    if fixture_ref:
        try:
            fixture = eval_fixtures.retrieval_fixture(str(fixture_ref))
        except KeyError:
            return CaseOutcome(error_code="INVALID_INPUT",
                               error="unknown embedding fixture")
        query = fixture["query"]
        documents = [(cid, cid) for cid in fixture["corpus_ids"]]
        relevant_ids = list(fixture["relevant_ids"])
    if not query or not documents:
        return CaseOutcome(error_code="INVALID_INPUT",
                           error="embedding eval requires query and documents")
    expected = item.get("expected") or {}
    if not relevant_ids:
        relevant_ids = list(expected.get("relevant_ids") or [])
    started = time.monotonic()
    try:
        qvec = _embed_texts(db, model, [str(query)], kind="query")[0]
        dvecs = _embed_texts(
            db, model, [text for _, text in documents], kind="document")
    except Exception as exc:
        return CaseOutcome(error_code="EMBEDDING_ERROR",
                           error=str(exc)[:500])
    scored = []
    for (doc_id, _text), vec in zip(documents, dvecs):
        scored.append((doc_id, _cosine(qvec, vec, model.metric or "cosine")))
    scored.sort(key=lambda pair: pair[1], reverse=True)
    ranked = [doc_id for doc_id, _ in scored]
    metrics = embedding_metrics.evaluate_retrieval_case(
        ranked, relevant_ids, latency_ms=(time.monotonic() - started) * 1000.0
    ) if relevant_ids else {}
    actual = _ranked_metrics_actual(
        expected, ranked, relevant_ids, metrics,
        parsed if isinstance(parsed, dict) else None)
    return CaseOutcome(
        actual=actual, latency_ms=(time.monotonic() - started) * 1000.0,
        detail={"ranked_ids": ranked, "metrics": metrics,
                "model_key": model.model_key})


def _case_ocr_quality(db: Session, ctx: dict, target_id: str,
                      item: dict) -> CaseOutcome:
    del db, ctx, target_id
    raw = item.get("input_ref") or ""
    parsed = _parse_ref(raw)
    if isinstance(parsed, str):
        try:
            eval_fixtures.ocr_fixture(parsed.strip())
            return CaseOutcome(
                error_code="TARGET_UNSUPPORTED",
                error="OCR fixture has no document bytes; supply JSON document input")
        except KeyError:
            return CaseOutcome(error_code="INVALID_INPUT",
                               error="ocr_quality input_ref must be a JSON document")
    if not isinstance(parsed, dict):
        return CaseOutcome(error_code="INVALID_INPUT",
                           error="ocr_quality input_ref must be a JSON document")
    doc = parsed.get("document") if isinstance(parsed.get("document"), dict) else parsed
    wire = dict(doc)
    if "data_b64" in wire and "images_b64" not in wire:
        mime = str(wire.get("mime_type") or wire.get("mime") or "image/png")
        try:
            data = base64.b64decode(str(wire.pop("data_b64")))
        except Exception:
            return CaseOutcome(error_code="INVALID_INPUT",
                               error="invalid base64 document data")
        images_b64 = [base64.b64encode(data).decode()] if mime.startswith("image/") else []
        wire.setdefault("images_b64", images_b64)
        wire.setdefault("mime_type", mime)
        wire.setdefault("native_text", None)
        wire.setdefault("content_hash", hashlib.sha256(data).hexdigest())
    if "doc_id" not in wire:
        wire["doc_id"] = f"eval-{item.get('id') or uuid.uuid4().hex}"
    if "images_b64" not in wire and "native_text" not in wire:
        return CaseOutcome(error_code="INVALID_INPUT",
                           error="ocr document needs images_b64 or data_b64")
    wire = {k: v for k, v in wire.items() if k in (
        "doc_id", "images_b64", "mime_type", "native_text", "content_hash")}
    client_factory = OCR_CLIENT_FACTORY
    if client_factory is None:
        from tollms.services.ocr.client import OcrClient

        client_factory = OcrClient
    started = time.monotonic()
    try:
        client = client_factory()
        body = _run_async(client.extract(
            [wire], idempotency_key=f"eval-ocr-{item.get('id') or uuid.uuid4().hex}"))
    except Exception as exc:
        return CaseOutcome(error_code="OCR_ERROR", error=str(exc)[:500])
    results = body.get("results") if isinstance(body, dict) else None
    if not isinstance(results, list) or not results:
        return CaseOutcome(error_code="OCR_ERROR",
                           error="ocr service returned no results")
    first = results[0] if isinstance(results[0], dict) else {}
    if first.get("status") != "ok" or first.get("result") is None:
        return CaseOutcome(
            error_code=first.get("error_code") or "OCR_ERROR",
            error=first.get("error") or "ocr extraction failed")
    predicted = first.get("result")
    if not isinstance(predicted, dict):
        return CaseOutcome(error_code="OCR_ERROR",
                           error="ocr result shape is invalid")
    latency_ms = (time.monotonic() - started) * 1000.0
    expected = item.get("expected") or {}
    if expected.get("match") == "gte" or expected.get("metric"):
        metrics = ocr_metrics.evaluate_ocr_case(
            predicted, expected, latency_ms=latency_ms)
        metric_name = str(expected.get("metric") or "score")
        actual = metrics.get(metric_name, 0.0)
        detail = {"metrics": metrics}
    else:
        actual = str(predicted.get("text") or "")
        detail = {"provenance": predicted.get("provenance")}
    return CaseOutcome(actual=actual, latency_ms=latency_ms, detail=detail)


def _case_tool_execution(db: Session, ctx: dict, target_id: str,
                         item: dict) -> CaseOutcome:
    try:
        tool_id = uuid.UUID(str(target_id))
    except (ValueError, TypeError):
        return CaseOutcome(error_code="TARGET_UNSUPPORTED",
                           error="tool_execution target_id must be a UUID")
    tool = db.get(Tool, tool_id)
    if tool is None or tool.is_deleted:
        return CaseOutcome(error_code="TARGET_UNSUPPORTED",
                           error="tool not found")
    parsed = _parse_ref(item.get("input_ref") or "")
    if not isinstance(parsed, dict):
        return CaseOutcome(error_code="INVALID_INPUT",
                           error="tool_execution input_ref must be a JSON args object")
    args = parsed.get("args") if isinstance(parsed.get("args"), dict) else parsed
    actor = _actor_user_id(db, ctx)
    if actor is None:
        return CaseOutcome(error_code="TARGET_UNSUPPORTED",
                           error="eval run has no resolvable executing user")
    started = time.monotonic()
    try:
        result = tool_registry.invoke(
            db, tool_id, dict(args), invoked_by=actor,
            org_id=tool.owner_org_id, transport=TOOL_TRANSPORT)
    except ApplicationException as exc:
        code = getattr(getattr(exc, "code", None), "value", None)
        message = str(exc)
        if "approval" in message.lower():
            code = "APPROVAL_REQUIRED"
        return CaseOutcome(error_code=code or "TOOL_ERROR", error=message[:500])
    except Exception as exc:
        return CaseOutcome(error_code="TOOL_ERROR", error=str(exc)[:500])
    latency = (time.monotonic() - started) * 1000.0
    if result.status != "succeeded":
        return CaseOutcome(
            error_code=result.error_code or "APPROVAL_REQUIRED",
            error=f"tool status {result.status}", latency_ms=latency)
    return CaseOutcome(actual=result.output or "", latency_ms=latency,
                       detail={"tool_id": str(tool_id)})


def _case_guardrail(db: Session, ctx: dict, target_id: str,
                    item: dict) -> CaseOutcome:
    try:
        policy_id = uuid.UUID(str(target_id))
    except (ValueError, TypeError):
        return CaseOutcome(error_code="TARGET_UNSUPPORTED",
                           error="guardrail target_id must be a policy UUID")
    policy = db.get(GuardrailPolicy, policy_id)
    if policy is None or policy.is_deleted:
        return CaseOutcome(error_code="TARGET_UNSUPPORTED",
                           error="guardrail policy not found")
    raw = item.get("input_ref") or ""
    parsed = _parse_ref(raw)
    if isinstance(parsed, dict) and isinstance(parsed.get("text"), str):
        text = parsed["text"]
    else:
        text, err = _extract_text(db, ctx, raw)
        if err:
            return CaseOutcome(error_code=err,
                               error="invalid guardrail input_ref")
    from tollms.services.guardrails import evaluation as guardrail_evaluation

    stage = "post" if (policy.stage or "").lower() == "post" else "pre"
    started = time.monotonic()
    result = _run_async(guardrail_evaluation.evaluate_policy(
        db, policy, text or "", stage=stage,
        ctx={"source": "eval"}, llm_user_id=_actor_user_id(db, ctx)))
    action = guardrail_evaluation.effective_action(policy, result)
    expected = item.get("expected") or {}
    if expected.get("match") == "gte":
        actual: Any = 1.0 if action == "blocked" else 0.0
    else:
        actual = action
    return CaseOutcome(
        actual=actual, latency_ms=(time.monotonic() - started) * 1000.0,
        detail={"verdict": result.get("verdict"), "action": action,
                "categories": result.get("categories") or [],
                "policy_id": str(policy_id)})


_DISPATCH: dict[str, Callable] = {
    "model_behavior": _case_model_behavior,
    "prompt_version": _case_prompt_version,
    "agent_version": _case_agent_version,
    "retrieval_quality": _case_retrieval_quality,
    "retrieval_config": _case_retrieval_quality,
    "embedding_quality": _case_embedding_quality,
    "ocr_quality": _case_ocr_quality,
    "tool_execution": _case_tool_execution,
    "guardrail": _case_guardrail,
}


def execute_case(
    db: Session, ctx: dict, target_type: str, target_id: str,
    item: dict,
) -> CaseOutcome:
    if not is_supported_target_type(target_type):
        return CaseOutcome(
            error_code="TARGET_UNSUPPORTED",
            error=f"unsupported eval target_type {target_type!r}")
    handler = _DISPATCH.get(target_type)
    if handler is None:
        return CaseOutcome(
            error_code="TARGET_UNSUPPORTED",
            error=f"no executor for target_type {target_type!r}")
    try:
        return handler(db, ctx, target_id, item)
    except Exception as exc:
        logger.warning("eval case execution failed: %s", type(exc).__name__,
                       exc_info=True)
        return CaseOutcome(
            error_code="EXECUTOR_ERROR",
            error=f"{type(exc).__name__}: {exc}"[:500])


def make_executor(db: Session, ctx: dict) -> Callable:
    def _execute(target_type: str, target_id: str, item: dict) -> CaseOutcome:
        return execute_case(db, ctx, target_type, target_id, item)

    return _execute
