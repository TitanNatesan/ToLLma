"""Periodic operations scheduler (APScheduler).

One engine, one scheduler (see JOB_DEFS): budget-hold expiry, approval-expiry
sweep every 5 minutes; usage rollups hourly; and daily — provider health
checks (24h), expired-token cleanup, account-deletion processing,
prompt-log cleanup, memory sweep, and terminal-row retention purge.
Model repository sync keeps its own scheduler. Request-driven queues
(agent runs, eval runs, KB ingest/migrations, memory embeddings) belong to
the single platform durable worker, never to this clock scheduler.

Every job uses its own per-job Valkey lock (``scheduler:<job-id>``) so
overlapping different jobs never starve each other; same-job ticks still
skip instead of double-running. Jobs are per-item exception-safe and
skipped under pytest — a failed job never takes down the process or
other jobs.
"""

import asyncio
import logging
import os
import uuid
from datetime import date, datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler

from tollms.db.session import SessionLocal
from tollms.services.cache import constants as cache_ttl
from tollms.services.cache import keys as cache_keys
from tollms.services.cache.locks import locked_sync
from tollms.services.observability.events import emit

logger = logging.getLogger(__name__)

_scheduler: BackgroundScheduler | None = None


def _job_lock(job_id: str):
    """Per-job lock context manager (distinct key per job id)."""
    return locked_sync(
        cache_keys.scheduler_job(job_id), cache_ttl.LOCK_SCHEDULER * 1000
    )


def _provider_health_job() -> None:
    """Re-validate every active provider so admin sees healthy/broken states."""
    from tollms.services import provider_health as health_engine

    with _job_lock("provider-health") as acquired:
        if not acquired:
            logger.warning("provider health check skipped: lock held")
            return
        db = SessionLocal()
        try:
            asyncio.run(health_engine.run_health_sweep(db))
        except Exception:
            logger.exception("provider health check crashed")
        finally:
            db.close()


def _usage_rollup_job() -> None:
    """Rebuild usage aggregates for yesterday + today (idempotent upsert)."""
    from tollms.services.admin import rollup as rollup_engine

    with _job_lock("usage-rollup") as acquired:
        if not acquired:
            logger.warning("usage rollup skipped: lock held")
            return
        today = date.today()
        db = SessionLocal()
        try:
            rows = rollup_engine.rebuild_range(db, today - timedelta(days=1), today)
            logger.info("usage rollup finished: %d rows", rows)
        except Exception:
            logger.exception("usage rollup crashed")
        finally:
            db.close()


def _budget_holds_job() -> None:
    """Expire stale budget holds (durable mirror of Valkey reservations).

    Valkey counters self-heal by TTL, so this sweep only retires the rows —
    it never touches usage accounting. Lock-guarded, fail-open, skipped
    under pytest like every other job.
    """
    from tollms.services.budgets import holds as hold_engine

    with _job_lock("budget-holds") as acquired:
        if not acquired:
            logger.warning("budget holds sweep skipped: lock held")
            return
        db = SessionLocal()
        try:
            closed = hold_engine.reconcile_expired(db)
            logger.info("budget holds sweep finished: %d stale holds expired", closed)
        except Exception:
            logger.exception("budget holds sweep crashed")
        finally:
            db.close()


def _cleanup_job() -> None:
    """Delete used OR expired password-reset tokens (single-use + time-boxed)."""
    from datetime import datetime, timezone

    from sqlalchemy import delete, or_

    from tollms.models.password_reset import PasswordResetToken

    with _job_lock("ops-cleanup") as acquired:
        if not acquired:
            logger.warning("ops cleanup skipped: lock held")
            return
        db = SessionLocal()
        try:
            result = db.execute(
                delete(PasswordResetToken).where(
                    or_(
                        PasswordResetToken.used_at.is_not(None),
                        PasswordResetToken.expires_at < datetime.now(timezone.utc),
                    )
                )
            )
            db.commit()
            logger.info("cleanup finished: %d used/expired reset tokens purged", result.rowcount)
        except Exception:
            db.rollback()
            logger.exception("cleanup crashed")
        finally:
            db.close()


# --- account deletion ----------------------------------------------------------
# Reminder windows are fixed (no settings): 7-day then 1-day before purge.

_DELETION_REMINDER_7D = timedelta(days=7)
_DELETION_REMINDER_1D = timedelta(days=1)


def _aware(moment: datetime) -> datetime:
    from datetime import timezone as _tz

    return moment if moment.tzinfo is not None else moment.replace(tzinfo=_tz.utc)


def _send_deletion_notices(db, now: datetime) -> None:
    """Stage 1 + due 7-day notice -> stage 2; stage 2 + due 1-day -> stage 3."""
    from sqlalchemy import select

    from tollms.models.user import User
    from tollms.services.email import send_account_deletion_reminder

    pending = db.scalars(
        select(User).where(
            User.deletion_scheduled_for.is_not(None),
            User.deletion_scheduled_for > now,
            User.is_deleted.is_(False),
        )
    ).all()
    for user in pending:
        try:
            scheduled = _aware(user.deletion_scheduled_for)
            stamp = scheduled.isoformat()
            if user.deletion_notice_stage == 1 and now >= scheduled - _DELETION_REMINDER_7D:
                send_account_deletion_reminder(user.email, 7, stamp)
                user.deletion_notice_stage = 2
                db.commit()
                logger.info("deletion 7-day notice sent: user_id=%s", user.id)
            elif user.deletion_notice_stage == 2 and now >= scheduled - _DELETION_REMINDER_1D:
                send_account_deletion_reminder(user.email, 1, stamp)
                user.deletion_notice_stage = 3
                db.commit()
                logger.info("deletion 1-day notice sent: user_id=%s", user.id)
        except Exception:
            db.rollback()
            logger.exception("deletion notice failed: user_id=%s", user.id)


def _drop_qdrant_points(by_collection: dict[str, list[str]], label: str) -> int:
    """Best-effort per-collection Qdrant point drops (account-purge path).

    Single-impl delegate (IF-03): ``services.memory_expiry._drop_grouped``
    owns the grouped ``{collection: [point_id]}`` drop loop; this stays a
    thin services-layer wrapper (services must never import tollms.api, so
    the api.kb.purge point seam stays off-limits). Same retention semantics:
    unreachable Qdrant drops 0 and only logs — PG hard deletes stay
    authoritative, and orphan points fail closed at read time (their KB rows
    / memory scopes are gone, so retrieval drops them).
    """
    from tollms.services import memory_expiry as _memory_engine

    if not by_collection:
        return 0
    store = _memory_engine._resolve_store(None)
    if store is None:
        logger.warning(
            "account purge: qdrant unavailable, %s points left for read-time drop",
            label, exc_info=True,
        )
        return 0
    return _memory_engine._drop_grouped(store, by_collection, f"account purge {label}")


def _delete_kb_object(uri: str) -> None:
    """Best-effort KB blob delete (never raises).

    Services-layer mirror of api.kb.purge._attachment_delete — same
    ``storage_root()/"kb"`` + ``://`` -> ``/`` layout the ingest path
    writes via ``kb://{kb}/{doc}/{file}`` storage_uris. api.* is off-limits
    to services, so the layout is repeated here instead of imported.
    """
    try:
        from tollms.services.gateway.attachments import storage_root

        root = (storage_root() / "kb").resolve()
        dest = (root / uri.replace("://", "/")).resolve()
        if dest == root or root not in dest.parents:
            return
        dest.unlink(missing_ok=True)
    except Exception:
        logger.warning("account purge: kb object delete failed: %s", uri, exc_info=True)


def _ensure_org_transfer(db, user_id: uuid.UUID) -> None:
    """Transfer-or-block gate for org ownership (fail fast, pre-delete).

    For every live org the user roots or belongs to: with no other live
    member -> raise an actionable error (never orphan an org; the caller
    records the failed audit row and the data is retained). Otherwise move
    root_user_id onto another live member when it points at the departing
    user; membership rows are deleted by the purge body. Soft-deleted orgs
    never block here (their husks fail closed on the root FK if truly
    unowned — pathological, no live data at stake).
    """
    from sqlalchemy import select

    from tollms.models.organization import Membership, MembershipState, Organization

    org_ids = set(
        db.scalars(
            select(Organization.id).where(
                Organization.root_user_id == user_id,
                Organization.is_deleted.is_(False),
            )
        ).all()
    ) | set(
        db.scalars(
            select(Membership.org_id).where(
                Membership.user_id == user_id,
                Membership.is_deleted.is_(False),
            )
        ).all()
    )
    for org_id in org_ids:
        others = list(
            db.scalars(
                select(Membership.user_id).where(
                    Membership.org_id == org_id,
                    Membership.user_id != user_id,
                    Membership.is_deleted.is_(False),
                    Membership.state != MembershipState.REMOVED.value,
                )
            ).all()
        )
        if not others:
            raise RuntimeError(
                f"account purge blocked: sole owner of organization {org_id}; "
                "transfer ownership or delete the organization first"
            )
        org = db.get(Organization, org_id)
        if org is not None and org.root_user_id == user_id:
            org.root_user_id = others[0]
            logger.info("account purge: org %s root transferred", org_id)


def _purge_user_valkey(key_ids: list[str], user_id: uuid.UUID) -> int:
    """Best-effort Valkey erasure for one purged account. Never raises.

    Only user-attributable scopes are scanned: per-API-key idempotency
    records (``tollma:idem:{key_id}:*`` — completed outcomes carry response
    text) plus the user_id-scoped analytics/search patterns. Auth
    ratelimit and login-attempt counters are keyed by client IP /
    sha256(email|ip) (core/rate_limit.py, cache/keys.py) and cannot be
    attributed to a user — they are never broad-flushed and expire by TTL
    instead. Sessions are revoked separately by the caller.
    """
    try:
        from tollms.services.cache.manager import cache_invalidate_sync

        specs = [
            cache_keys._key("idem", f"{key_id}:*")  # noqa: SLF001
            for key_id in key_ids
        ]
        specs.append(cache_keys.analytics_pattern(user_id))
        specs.append(cache_keys.search_pattern(user_id))
        removed = int(cache_invalidate_sync(*specs) or 0)
        if removed:
            logger.info("account purge dropped %d valkey keys", removed)
        return removed
    except Exception:
        logger.warning("account purge: valkey erasure failed", exc_info=True)
        return 0


def _run_purge_side_effects(work, key_hashes, user_id: uuid.UUID) -> dict[str, int]:
    """Post-commit purge I/O executor. Never raises; returned actuals are for logging only.

    ponytail: a crash between the caller's commit and this run leaves orphan
    bytes/cache until TTL/sweep; PG rows are already gone, so nothing to roll back.
    """
    from tollms.core import security
    from tollms.services.api_keys import keys as key_engine
    from tollms.services.gateway.attachments import delete_bytes

    attachment_paths = work.get("attachment_paths", [])
    kb_uris = work.get("kb_uris", [])
    for relpath in attachment_paths:
        delete_bytes(relpath)
    for uri in kb_uris:
        _delete_kb_object(uri)
    valkey_removed = _purge_user_valkey(work.get("key_ids", []), user_id)
    for key_hash in key_hashes:
        try:
            key_engine.invalidate_context(key_hash)
        except Exception:
            logger.exception(
                "account purge: api-key context invalidation failed: user_id=%s", user_id
            )
    sessions_revoked = 0
    try:
        sessions_revoked = asyncio.run(security.revoke_all_user_sessions(user_id))
    except Exception:
        logger.exception(
            "account purge: session revocation failed: user_id=%s", user_id
        )
    return {
        "sessions_revoked": sessions_revoked,
        "valkey_keys_removed": valkey_removed,
        "attachments_deleted": len(attachment_paths),
        "kb_objects_deleted": len(kb_uris),
    }


def _purge_privacy_plane(db, user_id: uuid.UUID) -> dict[str, int]:
    """Privacy plane of _purge_user_data. No commit; caller commits once."""
    from sqlalchemy import delete, select, update

    from tollms.models.privacy import ConsentRecord, DSREvent, DSRRequest, RetentionPolicy

    # --- privacy plane: consent/retention/DSR rows CASCADE off the user
    # row at the DB level; deleted explicitly here for erasure counts (DSR
    # events CASCADE off requests). Bare-UUID attributions on surviving
    # rows carry no FK and are nulled. ---
    consent_records = db.execute(
        delete(ConsentRecord).where(ConsentRecord.user_id == user_id)
    ).rowcount or 0
    retention_policies = db.execute(
        delete(RetentionPolicy).where(RetentionPolicy.user_id == user_id)
    ).rowcount or 0
    user_dsr_ids = select(DSRRequest.id).where(DSRRequest.user_id == user_id)
    dsr_events = db.execute(
        delete(DSREvent).where(DSREvent.dsr_id.in_(user_dsr_ids))
    ).rowcount or 0
    dsr_requests = db.execute(
        delete(DSRRequest).where(DSRRequest.user_id == user_id)
    ).rowcount or 0
    dsr_attribution_anonymized = (
        db.execute(
            update(DSRRequest)
            .where(DSRRequest.decided_by == user_id)
            .values(decided_by=None)
        ).rowcount or 0
    ) + (
        db.execute(
            update(DSREvent)
            .where(DSREvent.actor == user_id)
            .values(actor=None)
        ).rowcount or 0
    )

    return {
        "consent_records": consent_records,
        "retention_policies": retention_policies,
        "dsr_requests": dsr_requests,
        "dsr_events": dsr_events,
        "dsr_attribution_anonymized": dsr_attribution_anonymized,
    }


def _purge_tools_plane(db, user_id: uuid.UUID) -> dict[str, int]:
    """Tools plane of _purge_user_data. No commit; caller commits once."""
    from sqlalchemy import delete

    from tollms.models.tools import McpServer, Tool, ToolInvocation

    # --- tools plane: invocations first (tool_id RESTRICT), then tools
    # (credentials CASCADE), then MCP servers (tools held the RESTRICT
    # pointer). Secrets go later — credentials/servers point at them. ---
    tool_invocations = db.execute(
        delete(ToolInvocation).where(ToolInvocation.invoked_by == user_id)
    ).rowcount or 0
    tools = db.execute(
        delete(Tool).where(Tool.owner_user_id == user_id)
    ).rowcount or 0
    mcp_servers = db.execute(
        delete(McpServer).where(McpServer.owner_user_id == user_id)
    ).rowcount or 0

    return {
        "tool_invocations": tool_invocations,
        "tools": tools,
        "mcp_servers": mcp_servers,
    }


def _purge_prompt_plane(db, user_id: uuid.UUID) -> dict[str, int]:
    """Prompt plane of _purge_user_data. No commit; caller commits once."""
    from sqlalchemy import delete, func, select

    from tollms.models.prompts import PromptTemplate, PromptVersion

    # --- prompt plane: templates CASCADE versions. Agent->version
    # associations died with the agent plane; a surviving org agent version
    # bound to the user's version still RESTRICT-blocks here (fail-closed).
    user_template_ids = select(PromptTemplate.id).where(
        PromptTemplate.owner_user_id == user_id
    )
    prompt_versions = db.scalar(
        select(func.count())
        .select_from(PromptVersion)
        .where(PromptVersion.template_id.in_(user_template_ids))
    ) or 0
    prompt_templates = db.execute(
        delete(PromptTemplate).where(PromptTemplate.owner_user_id == user_id)
    ).rowcount or 0

    return {
        "prompt_templates": prompt_templates,
        "prompt_versions": prompt_versions,
    }


def _purge_eval_plane(db, user_id: uuid.UUID) -> dict[str, int]:
    """Eval plane of _purge_user_data. No commit; caller commits once."""
    from sqlalchemy import delete, func, select

    from tollms.models.evals import EvalDataset, EvalItem, EvalRun

    # --- eval plane: runs first (dataset_id RESTRICT), then datasets
    # (items CASCADE). Run target_ids are plain strings (no FK). ---
    user_dataset_ids = select(EvalDataset.id).where(
        EvalDataset.owner_user_id == user_id
    )
    eval_runs = db.execute(
        delete(EvalRun).where(EvalRun.dataset_id.in_(user_dataset_ids))
    ).rowcount or 0
    eval_items = db.scalar(
        select(func.count())
        .select_from(EvalItem)
        .where(EvalItem.dataset_id.in_(user_dataset_ids))
    ) or 0
    eval_datasets = db.execute(
        delete(EvalDataset).where(EvalDataset.owner_user_id == user_id)
    ).rowcount or 0

    return {
        "eval_runs": eval_runs,
        "eval_items": eval_items,
        "eval_datasets": eval_datasets,
    }


def _purge_agent_plane(db, user_id: uuid.UUID) -> dict[str, int]:
    """Agent plane of _purge_user_data. No commit; caller commits once."""
    from sqlalchemy import delete

    from tollms.models.agents import Agent, AgentGrant, AgentRun

    # --- agent plane (runs before agents: agent_version_id is RESTRICT;
    # grants addressed to the user die explicitly, grants on the user's own
    # agents CASCADE with the agent delete below) ---
    agent_runs = db.execute(
        delete(AgentRun).where(
            (AgentRun.owner_user_id == user_id)
            | (AgentRun.initiated_by_user_id == user_id)
        )
    ).rowcount or 0
    agent_grants = db.execute(
        delete(AgentGrant).where(AgentGrant.grantee_user_id == user_id)
    ).rowcount or 0
    agents = db.execute(
        delete(Agent).where(Agent.owner_user_id == user_id)
    ).rowcount or 0

    return {
        "agent_runs": agent_runs,
        "agent_grants": agent_grants,
        "agents": agents,
    }


def _purge_embedding_plane(db, user_id: uuid.UUID) -> dict[str, int]:
    """Embedding-model plane of _purge_user_data. No commit; caller commits once."""
    from sqlalchemy import delete

    from tollms.models.embedding_models import EmbeddingModel

    # --- embedding-model plane (after KBs + memory mappings that RESTRICT
    # model deletes; before secrets the models may point at). ---
    embedding_models = db.execute(
        delete(EmbeddingModel).where(EmbeddingModel.owner_user_id == user_id)
    ).rowcount or 0

    return {
        "embedding_models": embedding_models,
    }


def _purge_secrets_plane(db, user_id: uuid.UUID) -> dict[str, int]:
    """Secrets plane of _purge_user_data. No commit; caller commits once."""
    from sqlalchemy import delete, func, select

    from tollms.models.secrets import Secret, SecretAccessEvent, SecretVersion

    # --- secrets plane (highest sensitivity, after every secret-pointer
    # holder: tools, servers, embedding models). Events first (secret_id
    # RESTRICT), then secrets (versions CASCADE). ---
    user_secret_ids = select(Secret.id).where(Secret.owner_user_id == user_id)
    secret_access_events = db.execute(
        delete(SecretAccessEvent).where(
            SecretAccessEvent.secret_id.in_(user_secret_ids)
        )
    ).rowcount or 0
    secret_versions = db.scalar(
        select(func.count())
        .select_from(SecretVersion)
        .where(SecretVersion.secret_id.in_(user_secret_ids))
    ) or 0
    secrets = db.execute(
        delete(Secret).where(Secret.owner_user_id == user_id)
    ).rowcount or 0

    return {
        "secrets": secrets,
        "secret_versions": secret_versions,
        "secret_access_events": secret_access_events,
    }


def _purge_models_providers_plane(db, user_id: uuid.UUID) -> dict[str, int]:
    """Models/providers plane of _purge_user_data. No commit; caller commits once."""
    from sqlalchemy import delete, select

    from tollms.models.provider import Provider
    from tollms.models.registered_model import AIModel

    # Models before providers (models.provider_id has no ON DELETE action).
    models = db.execute(
        delete(AIModel).where(
            AIModel.provider_id.in_(
                select(Provider.id).where(Provider.user_id == user_id)
            )
        )
    ).rowcount or 0
    providers = db.execute(
        delete(Provider).where(Provider.user_id == user_id)
    ).rowcount or 0

    return {
        "models": models,
        "providers": providers,
    }


def _purge_api_key_plane(
    db, user_id: uuid.UUID
) -> tuple[dict[str, int | list[str]], list[str]]:
    """API-key/usage plane of _purge_user_data. No commit; caller commits once."""
    from sqlalchemy import delete, select, update

    from tollms.models.api_key import ApiKey
    from tollms.models.usage_aggregate import UsageDailyAggregate

    key_hashes = [
        row[0]
        for row in db.execute(select(ApiKey.key_hash).where(ApiKey.user_id == user_id)).all()
    ]
    # Valkey scoping needs live key ids (idem records are per-key_id);
    # captured before the ApiKey delete below.
    key_ids = [
        str(row[0])
        for row in db.execute(select(ApiKey.id).where(ApiKey.user_id == user_id)).all()
    ]
    api_keys = db.execute(delete(ApiKey).where(ApiKey.user_id == user_id)).rowcount or 0
    aggregates = db.execute(
        update(UsageDailyAggregate)
        .where(UsageDailyAggregate.user_id == user_id)
        .values(user_id=None)
    ).rowcount or 0

    return (
        {
            "api_keys": api_keys,
            "key_hashes": key_hashes,
            "usage_aggregates": aggregates,
        },
        key_ids,
    )


def _purge_prompt_logging_plane(db, user_id: uuid.UUID) -> dict[str, int]:
    """Prompt-logging plane of _purge_user_data. No commit; caller commits once."""
    from sqlalchemy import delete, select

    from tollms.models.guardrail import GuardrailPolicy, GuardrailTrigger
    from tollms.models.prompt_logging import (
        PromptLog,
        PromptLoggingKeyOverride,
        PromptLoggingKeyTarget,
        PromptLoggingSetting,
    )

    # Erasure ledger coverage (H1): user-attributed operational rows are
    # hard-deleted — content (prompt bodies, excerpts, request metadata)
    # must not survive de-linked. Counts-only aggregates stay anonymized.
    prompt_logs = db.execute(
        delete(PromptLog).where(PromptLog.user_id == user_id)
    ).rowcount or 0
    triggers = db.execute(
        delete(GuardrailTrigger).where(GuardrailTrigger.user_id == user_id)
    ).rowcount or 0
    policies = db.execute(
        delete(GuardrailPolicy).where(GuardrailPolicy.user_id == user_id)
    ).rowcount or 0
    setting_ids = select(PromptLoggingSetting.id).where(
        PromptLoggingSetting.user_id == user_id
    )
    key_targets = db.execute(
        delete(PromptLoggingKeyTarget).where(
            PromptLoggingKeyTarget.setting_id.in_(setting_ids)
        )
    ).rowcount or 0
    key_overrides = db.execute(
        delete(PromptLoggingKeyOverride).where(
            PromptLoggingKeyOverride.setting_id.in_(setting_ids)
        )
    ).rowcount or 0
    log_settings = db.execute(
        delete(PromptLoggingSetting).where(PromptLoggingSetting.user_id == user_id)
    ).rowcount or 0

    return {
        "prompt_logs": prompt_logs,
        "guardrail_triggers": triggers,
        "guardrail_policies": policies,
        "prompt_logging_settings": log_settings,
        "prompt_logging_key_targets": key_targets,
        "prompt_logging_key_overrides": key_overrides,
    }


def _purge_request_logs_plane(db, user_id: uuid.UUID) -> dict[str, int]:
    """Request-log plane of _purge_user_data. No commit; caller commits once."""
    from sqlalchemy import delete, update

    from tollms.models.accounting import UsageLedger
    from tollms.models.api_key import ApiRequestLog
    from tollms.models.request_log import ExportEvent, RequestLog

    request_logs = db.execute(
        delete(RequestLog).where(RequestLog.user_id == user_id)
    ).rowcount or 0
    api_request_logs = db.execute(
        delete(ApiRequestLog).where(ApiRequestLog.user_id == user_id)
    ).rowcount or 0
    # Canonical financial ledger rows stay (org/billing totals) but all
    # user-attributed fields are scrubbed on erasure.
    usage_ledger_anonymized = db.execute(
        update(UsageLedger)
        .where(UsageLedger.user_id == user_id)
        .values(
            user_id=None,
            ip_address=None,
            user_agent=None,
            device_type=None,
            platform=None,
            browser=None,
            country=None,
            city=None,
            region=None,
        )
    ).rowcount or 0
    export_events = db.execute(
        delete(ExportEvent).where(ExportEvent.user_id == user_id)
    ).rowcount or 0

    return {
        "request_logs": request_logs,
        "api_request_logs": api_request_logs,
        "usage_ledger_anonymized": usage_ledger_anonymized,
        "export_events": export_events,
    }


def _purge_notifications_plane(db, user_id: uuid.UUID) -> dict[str, int]:
    """Notifications plane of _purge_user_data. No commit; caller commits once."""
    from sqlalchemy import delete, update

    from tollms.models.organization import Notification
    from tollms.models.security_audit import SecurityAuditEvent

    notifications = db.execute(
        delete(Notification).where(Notification.user_id == user_id)
    ).rowcount or 0
    # Audit rows are retained for security forensics but de-identified:
    # actor attribution is nulled, hashes/ids stay for pattern analysis.
    audit_anonymized = db.execute(
        update(SecurityAuditEvent)
        .where(SecurityAuditEvent.actor_user_id == user_id)
        .values(actor_user_id=None)
    ).rowcount or 0

    return {
        "notifications": notifications,
        "security_audit_anonymized": audit_anonymized,
    }


def _purge_org_plane(db, user_id: uuid.UUID) -> dict[str, int]:
    """Org plane of _purge_user_data. No commit; caller commits once."""
    from sqlalchemy import delete, select, update

    from tollms.models.organization import (
        AuditLog,
        Invitation,
        Membership,
        MembershipPermissionSet,
        PermissionSet,
        TeamMembership,
    )
    from tollms.models.prompt_logging import PromptLoggingSetting

    # --- org plane (gate already passed: no sole live-org ownership here).
    # Link rows before memberships (both FKs are NO ACTION): team rosters,
    # then direct sets, then memberships. Surviving org rows keep working:
    # nullable user attributions are nulled, never deleted. ---
    membership_ids = select(Membership.id).where(Membership.user_id == user_id)
    org_team_memberships = db.execute(
        delete(TeamMembership).where(
            TeamMembership.membership_id.in_(membership_ids)
        )
    ).rowcount or 0
    org_membership_sets = db.execute(
        delete(MembershipPermissionSet).where(
            MembershipPermissionSet.membership_id.in_(membership_ids)
        )
    ).rowcount or 0
    org_memberships = db.execute(
        delete(Membership).where(Membership.user_id == user_id)
    ).rowcount or 0
    org_audit_anonymized = db.execute(
        update(AuditLog)
        .where(AuditLog.actor_user_id == user_id)
        .values(actor_user_id=None)
    ).rowcount or 0
    org_attribution_anonymized = (
        db.execute(
            update(Invitation)
            .where(Invitation.user_id == user_id)
            .values(user_id=None)
        ).rowcount or 0
    ) + (
        db.execute(
            update(Invitation)
            .where(Invitation.invited_by == user_id)
            .values(invited_by=None)
        ).rowcount or 0
    ) + (
        db.execute(
            update(PermissionSet)
            .where(PermissionSet.created_by == user_id)
            .values(created_by=None)
        ).rowcount or 0
    ) + (
        db.execute(
            update(PermissionSet)
            .where(PermissionSet.updated_by == user_id)
            .values(updated_by=None)
        ).rowcount or 0
    ) + (
        db.execute(
            update(PromptLoggingSetting)
            .where(PromptLoggingSetting.updated_by == user_id)
            .values(updated_by=None)
        ).rowcount or 0
    )

    return {
        "org_memberships": org_memberships,
        "org_team_memberships": org_team_memberships,
        "org_membership_sets": org_membership_sets,
        "org_audit_anonymized": org_audit_anonymized,
        "org_attribution_anonymized": org_attribution_anonymized,
    }


def _purge_user_data(db, user_id: uuid.UUID) -> dict:
    """Hard-delete one account's data in dependency order. No commit."""
    from sqlalchemy import delete, func, select

    from tollms.models.attachment import Attachment
    from tollms.models.conversation import Conversation
    from tollms.models.embedding_mappings import KbChunkEmbedding
    from tollms.models.kb import KbChunk, KbDocument, KnowledgeBase
    from tollms.models.memory import USER as MEMORY_USER_SCOPE, MemoryFact
    from tollms.services import memory_expiry as memory_engine

    # Org transfer-or-block gate first: a sole live-org owner raises here,
    # before any destructive step (caller rolls back + failed audit row).
    _ensure_org_transfer(db, user_id)

    # Collect disk paths first (deferred post-commit); CASCADE removes linked rows below.
    # Non-deleted rows only (soft-deleted rows already lost their bytes at
    # soft-delete time, and the reported count covers live rows).
    paths = [
        row[0]
        for row in db.execute(
            select(Attachment.storage_path).where(
                Attachment.user_id == user_id, Attachment.is_deleted.is_(False)
            )
        ).all()
    ]
    # Conversation delete CASCADEs messages -> versions/runs, linked
    # attachments, shares and the search index at the DB level.
    conversations = db.execute(
        delete(Conversation).where(Conversation.user_id == user_id)
    ).rowcount or 0
    # Strays: uploaded but never sent (conversation_id NULL, cascade missed).
    # Count live rows only; the delete itself takes soft-deleted strays too
    # (required: Attachment.user_id has no ON DELETE action, so every stray
    # must go before the user row can be deleted).
    strays = db.scalar(
        select(func.count())
        .select_from(Attachment)
        .where(
            Attachment.user_id == user_id,
            Attachment.conversation_id.is_(None),
            Attachment.is_deleted.is_(False),
        )
    ) or 0
    db.execute(
        delete(Attachment).where(
            Attachment.user_id == user_id, Attachment.conversation_id.is_(None)
        )
    )
    models_providers_counts = _purge_models_providers_plane(db, user_id)
    api_key_counts, key_ids = _purge_api_key_plane(db, user_id)
    prompt_logging_counts = _purge_prompt_logging_plane(db, user_id)
    request_logs_counts = _purge_request_logs_plane(db, user_id)
    notifications_counts = _purge_notifications_plane(db, user_id)
    agent_counts = _purge_agent_plane(db, user_id)
    # --- KB plane (before embedding models: KB embedding_model_id is
    # RESTRICT; agent->KB bindings already died with the agent plane).
    # Vectors drop best-effort via the services-layer Qdrant path, blobs
    # via the services-layer object mirror, PG rows CASCADE off the KB. ---
    kb_point_rows = db.execute(
        select(KbChunkEmbedding.collection_name, KbChunkEmbedding.point_id)
        .join(KbChunk, KbChunk.id == KbChunkEmbedding.chunk_id)
        .join(KbDocument, KbDocument.id == KbChunk.doc_id)
        .join(KnowledgeBase, KnowledgeBase.id == KbDocument.kb_id)
        .where(KnowledgeBase.owner_user_id == user_id)
    ).all()
    kb_by_collection: dict[str, list[str]] = {}
    for collection_name, point_id in kb_point_rows:
        kb_by_collection.setdefault(str(collection_name), []).append(str(point_id))
    kb_points_dropped = _drop_qdrant_points(kb_by_collection, "kb")
    kb_uris = [
        row[0]
        for row in db.execute(
            select(KbDocument.storage_uri)
            .join(KnowledgeBase, KnowledgeBase.id == KbDocument.kb_id)
            .where(KnowledgeBase.owner_user_id == user_id)
        ).all()
    ]
    kb_objects_deleted = len(kb_uris)
    knowledge_bases = db.execute(
        delete(KnowledgeBase).where(KnowledgeBase.owner_user_id == user_id)
    ).rowcount or 0
    tools_counts = _purge_tools_plane(db, user_id)
    prompt_counts = _purge_prompt_plane(db, user_id)
    eval_counts = _purge_eval_plane(db, user_id)
    # --- memory plane: facts carry no user FK (scope_type/scope_id).
    # Canonical vector drops first (mapping read-back, grouped), then facts
    # (mappings CASCADE). Before embedding models (mapping RESTRICT). ---
    mem_fact_ids = list(
        db.scalars(
            select(MemoryFact.id).where(
                MemoryFact.scope_type == MEMORY_USER_SCOPE,
                MemoryFact.scope_id == user_id,
            )
        ).all()
    )
    memory_points_dropped = (
        memory_engine.drop_fact_points(db, mem_fact_ids) if mem_fact_ids else 0
    )
    memory_facts = db.execute(
        delete(MemoryFact).where(
            MemoryFact.scope_type == MEMORY_USER_SCOPE,
            MemoryFact.scope_id == user_id,
        )
    ).rowcount or 0
    embedding_counts = _purge_embedding_plane(db, user_id)
    secrets_counts = _purge_secrets_plane(db, user_id)
    privacy_counts = _purge_privacy_plane(db, user_id)
    org_counts = _purge_org_plane(db, user_id)
    # No-code planes (DB-enforced, FK ondelete verified in models/*):
    # scores (user CASCADE), conversation shares + search entries
    # (conversation CASCADE, user SET NULL), message history + benchmark
    # runs (user SET NULL), incidents/vulns/complaints/legal-request
    # reporters + owners + verifiers (SET NULL), API-key issued_by/
    # created_by (SET NULL), agent approvals decided_by + run cancelled_by
    # (SET NULL), secret-access actors on surviving secrets (SET NULL),
    # run api_key/conversation pointers (SET NULL), prompt-version agent
    # pointers (SET NULL). AbuseReport.reporter_user_id is CASCADE: the
    # reporter's own intake dies with the account (intended — reporter
    # erasure covers their reports; cascade direction unchanged).
    # Valkey/disk/cache side effects are deferred: collected in _post_commit
    # below and run by _run_purge_side_effects after the caller's commit
    # (DB-08 post-commit I/O). Qdrant drops above stay in-transaction.
    return {
        "conversations": conversations,
        "attachments": len(paths),
        "stray_attachments": strays,
        **models_providers_counts,
        **api_key_counts,
        **prompt_logging_counts,
        **request_logs_counts,
        **notifications_counts,
        **agent_counts,
        "kb_points_dropped": kb_points_dropped,
        "kb_objects_deleted": kb_objects_deleted,
        "knowledge_bases": knowledge_bases,
        **tools_counts,
        **prompt_counts,
        **eval_counts,
        "memory_facts": memory_facts,
        "memory_points_dropped": memory_points_dropped,
        **embedding_counts,
        **secrets_counts,
        **privacy_counts,
        **org_counts,
        "_post_commit": {
            "attachment_paths": paths,
            "kb_uris": kb_uris,
            "key_ids": key_ids,
        },
    }


def _purge_due_accounts(db, now: datetime) -> None:
    """Hard-purge accounts past scheduled_for. Per-user transaction: failure
    rolls back that user, writes a failed audit row, and continues."""
    from sqlalchemy import select

    from tollms.models.purge_audit import PurgeAuditLog
    from tollms.models.user import User
    from tollms.services.email import send_account_purged

    due = db.scalars(
        select(User).where(
            User.deletion_scheduled_for.is_not(None),
            User.deletion_scheduled_for <= now,
            User.is_deleted.is_(False),
        )
    ).all()
    for user in due:
        user_id, email = user.id, user.email
        try:
            if _legal_hold_active(db):
                logger.warning("purge deferred for %s: active legal hold", user_id)
                continue
            # Per-user legal-hold carve-out: acceptance rows are append-only
            # evidence (no UPDATE/DELETE path) and their user_id FK has no
            # ON DELETE action, so erasure cannot proceed past them — legal
            # hold beats erasure. Deferred like the global hold above: the
            # account stays pending, no audit row.
            from tollms.models.legal import LegalAcceptance

            retained = db.execute(
                select(LegalAcceptance.id)
                .where(LegalAcceptance.user_id == user_id)
                .limit(1)
            ).first()
            if retained is not None:
                logger.warning(
                    "purge deferred for %s: legal acceptances retained (carve-out)",
                    user_id,
                )
                continue
            counts = _purge_user_data(db, user_id)
            work = counts.pop("_post_commit")
            key_hashes = counts.pop("key_hashes")
            # password_reset rows CASCADE off the user row here.
            db.delete(user)
            db.add(
                PurgeAuditLog(
                    deleted_user_id=user_id, purged_at=now, counts=counts, result="ok"
                )
            )
            db.commit()
            executor_result = _run_purge_side_effects(work, key_hashes, user_id)
            send_account_purged(email)
            logger.info(
                "account purged: user_id=%s counts=%s executor_result=%s",
                user_id,
                counts,
                executor_result,
            )
            emit("account.purged", user_id=str(user_id), result="ok")
        except Exception as exc:
            db.rollback()
            try:
                db.add(
                    PurgeAuditLog(
                        deleted_user_id=user_id,
                        purged_at=now,
                        counts={},
                        result="failed",
                        error=str(exc)[:2000],
                    )
                )
                db.commit()
            except Exception:
                db.rollback()
            logger.exception("account purge failed: user_id=%s", user_id)
            emit("account.purged", user_id=str(user_id), result="failed")


def _legal_hold_active(db) -> bool:
    """Fail-closed legal-hold gate for the purge engine (F: hold_active).

    Queries LegalRequest directly — services must not import api.*.
    Unreadable hold table blocks purging (fail closed).
    """
    try:
        from sqlalchemy import select

        from tollms.models.incidents import LegalRequest

        row = db.execute(
            select(LegalRequest.id).where(
                LegalRequest.is_deleted.is_(False),
                LegalRequest.hold_active.is_(True),
            ).limit(1)
        ).first()
        return row is not None
    except Exception:
        logger.warning("legal-hold check failed", exc_info=True)
        return True


def _deletion_job() -> None:
    """Reminders (7-day, 1-day) then hard purge of due deletion requests."""
    from datetime import datetime, timezone

    with _job_lock("account-deletion") as acquired:
        if not acquired:
            logger.warning("account deletion job skipped: lock held")
            return
        db = SessionLocal()
        try:
            now = datetime.now(timezone.utc)
            _send_deletion_notices(db, now)
            _purge_due_accounts(db, now)
        except Exception:
            logger.exception("account deletion job crashed")
        finally:
            db.close()


# NOTE: No orphan sweep. Explicit maintenance only: DELETE
# /api/v1/conversations/{id} (existing API). Hidden empty conversations stay
# hidden via the message_count filter (frontend behavior, untouched).

def _memory_sweep_job() -> None:
    """Expire past-``expires_at`` memory facts (active -> deleted).

    Delegates to the canonical ``services.memory_expiry.sweep_expired_memory``
    (single implementation - PG tombstone + Qdrant point drops by mapping
    ``point_id`` read-back; no duplicated literals here). No api imports:
    services must never import tollms.api (boundary test enforced).
    """
    from tollms.services.memory_expiry import (
        sweep_expired_memory as _sweep_expired_memory,
    )

    with _job_lock("memory-sweep") as acquired:
        if not acquired:
            logger.warning("memory sweep skipped: lock held")
            return
        db = SessionLocal()
        try:
            count = _sweep_expired_memory(db)
            logger.info("memory sweep finished: %d facts expired", count)
        except Exception:
            logger.exception("memory sweep crashed")
        finally:
            db.close()


def _promptlog_cleanup_job() -> None:
    """Expire prompt-log bodies: per-row expires_at TTL, then the
    zero-retention retroactive pass (leftover bodies under live
    zero-retention scopes). Metadata rows are never deleted."""
    from tollms.services.prompt_logging import retention as retention_engine

    with _job_lock("promptlog-cleanup") as acquired:
        if not acquired:
            logger.warning("promptlog cleanup skipped: lock held")
            return
        db = SessionLocal()
        try:
            count = retention_engine.expire_due_logs(db)
            zero = retention_engine.expire_zero_retention_logs(db)
            from tollms.services.agents import executor as agent_executor

            scrubbed = agent_executor.scrub_terminal_run_inputs(db)
            logger.info(
                "promptlog cleanup finished: %d rows expired, %d zero-retention, "
                "%d terminal agent inputs scrubbed",
                count, zero, scrubbed)
        except Exception:
            logger.exception("promptlog cleanup crashed")
        finally:
            db.close()


def _retention_purge_job() -> None:
    """Hard-purge terminal retention rows past their windows (daily).

    Budget holds (settled/refunded/expired), budget events, durable outbox
    rows (180 days; audit/idempotency only, no stream consumer), and terminal
    KB ingest jobs (done/failed). Open/live rows are never touched — each
    engine filters by terminal state or retention timestamp. Lock-guarded,
    fail-open, idempotent (deleted rows stay deleted; a rerun purges zero).
    """
    from tollms.services.budgets import holds as hold_engine
    from tollms.services.budgets import pools as pools_engine
    from tollms.services.kb import sweeper as sweeper_engine
    from tollms.services.outbox import append as outbox_engine

    with _job_lock("retention-purge") as acquired:
        if not acquired:
            logger.warning("retention purge skipped: lock held")
            return
        db = SessionLocal()
        try:
            holds = hold_engine.purge_terminal(db)
            events = pools_engine.purge_old_events(db)
            outbox = outbox_engine.purge_old_events(db)
            jobs = sweeper_engine.purge_terminal_jobs(db)
            logger.info(
                "retention purge finished: %d holds, %d events, %d outbox, %d kb jobs",
                holds, events, outbox, jobs)
        except Exception:
            logger.exception("retention purge crashed")
        finally:
            db.close()


def _approval_expiry_job() -> None:
    """Expire pending agent approvals past expires_at (runs fail approval_expired)."""
    from tollms.services.tools import approvals as approvals_engine

    with _job_lock("approval-expiry") as acquired:
        if not acquired:
            logger.warning("approval expiry sweep skipped: lock held")
            return
        db = SessionLocal()
        try:
            expired = approvals_engine.sweep_expired_approvals(db)
            logger.info("approval expiry sweep finished: %d gates expired", expired)
        except Exception:
            logger.exception("approval expiry sweep crashed")
        finally:
            db.close()


# --- job definitions ---------------------------------------------------------
# Module-level table consumed by start() so tests can assert the schedule
# without starting the scheduler under pytest.

# Dedup policy (every entry): coalesce missed runs into one, never run two
# copies concurrently, tolerate late firing well under the interval
# (5m jobs: 120s grace; 1h job: 600s; 24h/1d jobs: 3600s).
# Lock note: each job guards on its own ``scheduler:<job-id>`` lock, so
# different jobs never starve each other; same-job overlap skips and
# self-heals on its next tick.
JOB_DEFS: tuple[dict, ...] = (
    {
        "id": "budget-holds",
        "func": _budget_holds_job,
        "trigger": "interval",
        "minutes": 5,
        "misfire_grace_time": 120,
        "coalesce": True,
        "max_instances": 1,
    },
    {
        "id": "approval-expiry",
        "func": _approval_expiry_job,
        "trigger": "interval",
        "minutes": 5,
        "misfire_grace_time": 120,
        "coalesce": True,
        "max_instances": 1,
    },
    {
        "id": "provider-health",
        "func": _provider_health_job,
        "trigger": "interval",
        "hours": 24,
        "misfire_grace_time": 3600,
        "coalesce": True,
        "max_instances": 1,
    },
    {
        "id": "usage-rollup",
        "func": _usage_rollup_job,
        "trigger": "interval",
        "hours": 1,
        "misfire_grace_time": 600,
        "coalesce": True,
        "max_instances": 1,
    },
    {
        "id": "ops-cleanup",
        "func": _cleanup_job,
        "trigger": "interval",
        "days": 1,
        "misfire_grace_time": 3600,
        "coalesce": True,
        "max_instances": 1,
    },
    {
        "id": "account-deletion",
        "func": _deletion_job,
        "trigger": "interval",
        "days": 1,
        "misfire_grace_time": 3600,
        "coalesce": True,
        "max_instances": 1,
    },
    {
        "id": "promptlog-cleanup",
        "func": _promptlog_cleanup_job,
        "trigger": "interval",
        "days": 1,
        "misfire_grace_time": 3600,
        "coalesce": True,
        "max_instances": 1,
    },
    {
        "id": "memory-sweep",
        "func": _memory_sweep_job,
        "trigger": "interval",
        "days": 1,
        "misfire_grace_time": 3600,
        "coalesce": True,
        "max_instances": 1,
    },
    {
        "id": "retention-purge",
        "func": _retention_purge_job,
        "trigger": "interval",
        "days": 1,
        "misfire_grace_time": 3600,
        "coalesce": True,
        "max_instances": 1,
    },
)


def start() -> None:
    """Start the operations scheduler. Idempotent; skipped under pytest.

    Replica policy: deploy a single active replica. Each job uses its own
    Valkey lock as crash-recovery dedup, not leader election — a second live
    scheduler would contend per job and log skips, never double-run.
    """
    global _scheduler
    if _scheduler is not None or os.getenv("PYTEST_CURRENT_TEST"):
        return
    sched = BackgroundScheduler(timezone="UTC")
    for job in JOB_DEFS:
        func = job["func"]
        job_id = job["id"]
        trigger = job.get("trigger", "interval")
        options = {k: v for k, v in job.items() if k not in ("func", "id", "trigger")}
        sched.add_job(func, trigger, id=job_id, replace_existing=True, **options)
    sched.start()
    _scheduler = sched
    logger.info("operations scheduler started (holds 5m, approvals 5m, health 24h, rollup 1h, cleanup 1d, deletion 1d, promptlog 1d, memory 1d, retention 1d; dedup: coalesce=True, max_instances=1, per-job locks, per-job misfire grace)")


def shutdown() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
