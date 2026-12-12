"""DB-09/SEC-10 account-purge plane coverage (tester-owned; src/ untouched).

Proves ``_purge_user_data`` (backend/src/tollms/services/jobs/scheduler.py:271)
and ``_purge_due_accounts`` (:696) erase all 11 planes added in full
remediation, defer on legal hold, and block sole-org-ownership:

* ``test_purge_all_planes_zero_rows`` — one due user seeded with rows in
  every plane (agents, KB, tools, prompts, evals, memory, embedding models,
  secrets, privacy, org + transfer) -> ``_purge_due_accounts`` -> PG rows
  zero per plane, ``PurgeAuditLog`` result ok, all new counts keys present.
* ``test_purge_legal_hold_defers`` — per-user acceptance carve-out (:725)
  and the global hold gate (:717) each leave the account pending with no
  audit row.
* ``test_purge_sole_org_owner_blocked`` — transfer-or-block (:219) fails
  closed with a failed audit row carrying an actionable error; no orphan org.
* ``test_purge_best_effort_backends_never_raise`` — Qdrant/object drops are
  best-effort (:161, :199, memory_expiry.drop_fact_points); PG deletes stay
  authoritative. Qdrant/object stores are unreachable in TEST DB, so vector
  drops are proven via the monkeypatched seams + a no-raise check of the real
  helpers (NEEDS-LIVE follow-up for a real vector round-trip).

Baseline: 11 planes + legal-hold deferral + org transfer-or-block; existing
COMPLETED blocks (conversations/providers/keys/logs) untouched — covered by
test_account_deletion.py / test_audit_trustabuse.py.
Graphify index stale for this task; model shapes taken via grep + direct
reads of models/*.py (limitation recorded, no graph queries used).
Isolated TEST DB (conftest hard-cleans all tables between tests). Never prod.
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from sqlalchemy import func, select
from sqlalchemy.orm import Session

import tollms.models.agents  # noqa: F401 — register tables
import tollms.models.embedding_mappings  # noqa: F401
import tollms.models.embedding_models  # noqa: F401
import tollms.models.evals  # noqa: F401
import tollms.models.incidents  # noqa: F401
import tollms.models.kb  # noqa: F401
import tollms.models.legal  # noqa: F401
import tollms.models.memory  # noqa: F401
import tollms.models.organization  # noqa: F401
import tollms.models.privacy  # noqa: F401
import tollms.models.prompts  # noqa: F401
import tollms.models.purge_audit  # noqa: F401
import tollms.models.secrets  # noqa: F401
import tollms.models.security_audit  # noqa: F401
import tollms.models.tools  # noqa: F401
from tollms.models.agents import Agent, AgentGrant, AgentRun, AgentVersion
from tollms.models.attachment import Attachment
from tollms.models.embedding_mappings import KbChunkEmbedding, MemoryFactEmbedding
from tollms.models.embedding_models import EmbeddingModel
from tollms.models.evals import EvalDataset, EvalItem, EvalRun
from tollms.models.incidents import LegalRequest
from tollms.models.kb import KbChunk, KbDocument, KnowledgeBase
from tollms.models.legal import LegalAcceptance
from tollms.models.memory import MemoryFact
from tollms.models.organization import (
    AuditLog,
    Invitation,
    Membership,
    MembershipPermissionSet,
    Notification,
    Organization,
    PermissionSet,
    Team,
    TeamMembership,
)
from tollms.models.privacy import (
    ConsentRecord,
    DSREvent,
    DSRRequest,
    RetentionPolicy,
)
from tollms.models.prompts import PromptTemplate, PromptVersion
from tollms.models.purge_audit import PurgeAuditLog
from tollms.models.secrets import Secret, SecretAccessEvent, SecretVersion
from tollms.models.security_audit import SecurityAuditEvent
from tollms.models.tools import McpServer, Tool, ToolInvocation
from tollms.models.user import User
from tollms.services.email import service as email_service
from tollms.services.jobs import scheduler

# Every counts key the 11 new planes must report (scheduler.py:643-693).
NEW_COUNT_KEYS = [
    "agent_runs", "agent_grants", "agents",
    "kb_points_dropped", "kb_objects_deleted", "knowledge_bases",
    "tool_invocations", "tools", "mcp_servers",
    "prompt_templates", "prompt_versions",
    "eval_runs", "eval_items", "eval_datasets",
    "memory_facts", "memory_points_dropped",
    "embedding_models",
    "secrets", "secret_versions", "secret_access_events",
    "consent_records", "retention_policies",
    "dsr_requests", "dsr_events", "dsr_attribution_anonymized",
    "org_memberships", "org_team_memberships", "org_membership_sets",
    "org_audit_anonymized", "org_attribution_anonymized",
]


def _tag(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def _due(db: Session, uid: uuid.UUID) -> None:
    now = datetime.now(timezone.utc)
    row = db.get(User, uid)
    assert row is not None
    row.deletion_requested_at = now - timedelta(days=16)
    row.deletion_scheduled_for = now - timedelta(hours=1)
    row.deletion_notice_stage = 1
    db.commit()


def _user_attr_count(db: Session, model, column: str, uid: uuid.UUID) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(model)
            .where(getattr(model, column) == uid)
        )
        or 0
    )


def _seed_all_planes(db: Session, a: uuid.UUID, b: uuid.UUID) -> dict:
    """One row per plane for user A; user B owns the surviving shared rows."""
    from tollms.core.crypto import encrypt

    # --- embedding-model plane first (KB + memory mappings RESTRICT on it) ---
    emb = EmbeddingModel(
        model_key=_tag("purge-emb"), provider="local", dimensions=4,
        owner_user_id=a,
    )
    db.add(emb)
    db.flush()

    # --- agent plane (version needed: runs RESTRICT on it) ---
    agent = Agent(owner_user_id=a, name=_tag("agent"))
    db.add(agent)
    db.flush()
    aver = AgentVersion(
        agent_id=agent.id, version_no=1, instructions="do",
        model_config={}, execution_limits={}, created_by=a,
    )
    db.add(aver)
    db.flush()
    db.add(AgentRun(
        agent_version_id=aver.id, agent_id=agent.id, owner_user_id=a,
        initiated_by_user_id=a, trace_id="t", idempotency_key=_tag("k"),
    ))
    db.add(AgentGrant(agent_id=agent.id, grantee_user_id=a, role="runner"))

    # --- KB plane (doc -> chunk -> mapping; blob URI never hits disk) ---
    kb = KnowledgeBase(
        owner_user_id=a, name=_tag("kb"), embedding_model_id=emb.id)
    db.add(kb)
    db.flush()
    doc = KbDocument(
        kb_id=kb.id, filename="d.txt", mime="text/plain", size_bytes=4,
        storage_uri=f"kb://{_tag('kb')}/doc.txt",
        content_hash=_tag("hash"), version_no=1,
    )
    db.add(doc)
    db.flush()
    chunk = KbChunk(doc_id=doc.id, chunk_no=0, chars="hi", token_count=1)
    db.add(chunk)
    db.flush()
    db.add(KbChunkEmbedding(
        chunk_id=chunk.id, embedding_model_id=emb.id,
        collection_name="kb-test", indexing_status="indexed",
    ))

    # --- tools plane (invocation -> tool -> server; no secret pointers) ---
    srv = McpServer(
        owner_user_id=a, name=_tag("srv"), base_url="http://mock",
        transport="sse",
    )
    db.add(srv)
    db.flush()
    tool = Tool(
        owner_user_id=a, kind="http", name=_tag("tool"), schema_={})
    db.add(tool)
    db.flush()
    db.add(ToolInvocation(
        tool_id=tool.id, invoked_by=a, args_hash="h", status="succeeded"))

    # --- prompt plane (versions CASCADE with the template) ---
    tmpl = PromptTemplate(owner_user_id=a, name=_tag("tmpl"))
    db.add(tmpl)
    db.flush()
    db.add(PromptVersion(
        template_id=tmpl.id, version_no=1, user_template="hi {{x}}",
        sha256="a" * 64, created_by=a,
    ))

    # --- eval plane (runs RESTRICT on datasets; items CASCADE) ---
    ds = EvalDataset(owner_user_id=a, name=_tag("ds"))
    db.add(ds)
    db.flush()
    db.add(EvalItem(dataset_id=ds.id, input_ref="in", expected={}))
    db.add(EvalRun(dataset_id=ds.id, target_type="model_behavior",
                   target_id="t1"))

    # --- memory plane (mapping RESTRICTs the model; facts carry no user FK)
    fact = MemoryFact(scope_type="user", scope_id=a, content_cipher="c",
                      provenance={})
    db.add(fact)
    db.flush()
    db.add(MemoryFactEmbedding(
        fact_id=fact.id, embedding_model_id=emb.id,
        collection_name="mem-test", indexing_status="indexed",
    ))

    # --- secrets plane (events RESTRICT; versions CASCADE) ---
    sec = Secret(owner_user_id=a, name=_tag("sec"), kind="tool",
                 created_by=a)
    db.add(sec)
    db.flush()
    db.add(SecretVersion(secret_id=sec.id, version_no=1,
                         encrypted_blob=encrypt('{"material": "x"}'),
                         created_by=a))
    db.add(SecretAccessEvent(secret_id=sec.id, actor_user_id=a,
                             purpose={"action": "rotate"}))

    # --- privacy plane (A's own rows die; B's attributed rows are nulled) ---
    db.add(ConsentRecord(user_id=a, category="analytics", status="granted",
                         version=1))
    db.add(RetentionPolicy(user_id=a, data_category="conversations",
                           retention_days=30))
    now = datetime.now(timezone.utc)
    areq = DSRRequest(user_id=a, type="erasure", status="submitted",
                      due_at=now + timedelta(days=30))
    breq = DSRRequest(user_id=b, type="access", status="submitted",
                       due_at=now + timedelta(days=30), decided_by=a)
    db.add_all([areq, breq])
    db.flush()
    db.add(DSREvent(dsr_id=areq.id, to_status="submitted"))
    db.add(DSREvent(dsr_id=breq.id, to_status="submitted", actor=a))

    # --- org plane: shared org rooted at A with fellow member B (transfer) --
    org = Organization(name=_tag("org"), slug=_tag("slug"), root_user_id=a)
    db.add(org)
    db.flush()
    ma = Membership(org_id=org.id, user_id=a)
    mb = Membership(org_id=org.id, user_id=b)
    db.add_all([ma, mb])
    db.flush()
    team = Team(org_id=org.id, name=_tag("team"))
    db.add(team)
    db.flush()
    db.add(TeamMembership(team_id=team.id, membership_id=ma.id))
    pset = PermissionSet(org_id=org.id, name=_tag("ps"), created_by=a,
                         updated_by=a)
    db.add(pset)
    db.flush()
    db.add(MembershipPermissionSet(membership_id=ma.id, set_id=pset.id))
    db.add(Invitation(org_id=org.id, email=f"{_tag('i')}@tollma.ai",
                      user_id=a, kind="invite", status="pending",
                      token=_tag("tok1"),
                      expires_at=now + timedelta(days=7)))
    db.add(Invitation(org_id=org.id, email=f"{_tag('j')}@tollma.ai",
                      user_id=b, invited_by=a, kind="invite",
                      status="pending", token=_tag("tok2"),
                      expires_at=now + timedelta(days=7)))
    db.add(AuditLog(org_id=org.id, actor_user_id=a, action="member.add",
                    target={}))

    # --- legacy-adjacent rows the purge also touches ---
    db.add(Notification(user_id=a, kind="info", title="hi"))
    db.add(SecurityAuditEvent(actor_type="user", actor_user_id=a,
                              event_type="auth.login"))
    db.commit()
    return {"org_id": org.id, "agent_id": agent.id, "kb_id": kb.id,
            "tool_id": tool.id, "tmpl_id": tmpl.id, "ds_id": ds.id,
            "fact_id": fact.id, "emb_id": emb.id, "sec_id": sec.id}


def test_purge_all_planes_zero_rows(
    client, db: Session, user_factory, monkeypatch
) -> None:
    a = user_factory("purge-planes@tollma.ai")
    b = user_factory("purge-survivor@tollma.ai")
    auid, buid = uuid.UUID(a["id"]), uuid.UUID(b["id"])
    seed = _seed_all_planes(db, auid, buid)

    # Baseline: signup must not leave legal carve-out rows for A, and no
    # global hold may be active (else the purge would rightly defer).
    assert db.scalars(
        select(LegalAcceptance).where(LegalAcceptance.user_id == auid)
    ).all() == []  # scheduler.py:727 carve-out must not trigger
    assert not scheduler._legal_hold_active(db)  # scheduler.py:717 gate open

    kb_dropped: dict = {}
    mem_dropped: dict = {}

    def _fake_kb(by_collection: dict, label: str = "") -> int:
        kb_dropped.update(by_collection)
        return sum(len(v) for v in by_collection.values())

    monkeypatch.setattr(scheduler, "_drop_qdrant_points", _fake_kb)
    monkeypatch.setattr(
        "tollms.services.memory_expiry.drop_fact_points",
        lambda _db, ids: mem_dropped.update(count=len(ids)) or len(ids),
    )
    email_service.outbox.clear()
    _due(db, auid)

    scheduler._purge_due_accounts(db, datetime.now(timezone.utc))  # :696
    db.expire_all()

    # --- PG authoritative deletes: zero user rows per plane ---
    assert db.get(User, auid) is None
    assert _user_attr_count(db, Agent, "owner_user_id", auid) == 0
    assert _user_attr_count(db, AgentGrant, "grantee_user_id", auid) == 0
    assert _user_attr_count(db, AgentRun, "owner_user_id", auid) == 0
    assert _user_attr_count(db, AgentRun, "initiated_by_user_id", auid) == 0
    assert _user_attr_count(db, KnowledgeBase, "owner_user_id", auid) == 0
    assert db.scalar(select(func.count()).select_from(KbChunk).join(
        KbDocument, KbDocument.id == KbChunk.doc_id).join(
        KnowledgeBase, KnowledgeBase.id == KbDocument.kb_id).where(
        KnowledgeBase.owner_user_id == auid)) == 0
    assert _user_attr_count(db, Tool, "owner_user_id", auid) == 0
    assert _user_attr_count(db, McpServer, "owner_user_id", auid) == 0
    assert _user_attr_count(db, ToolInvocation, "invoked_by", auid) == 0
    assert _user_attr_count(db, PromptTemplate, "owner_user_id", auid) == 0
    assert db.scalar(select(func.count()).select_from(PromptVersion).join(
        PromptTemplate,
        PromptTemplate.id == PromptVersion.template_id).where(
        PromptTemplate.owner_user_id == auid)) == 0
    assert _user_attr_count(db, EvalDataset, "owner_user_id", auid) == 0
    assert db.scalar(select(func.count()).select_from(EvalItem).join(
        EvalDataset, EvalDataset.id == EvalItem.dataset_id).where(
        EvalDataset.owner_user_id == auid)) == 0
    assert db.scalar(select(func.count()).select_from(EvalRun).join(
        EvalDataset, EvalDataset.id == EvalRun.dataset_id).where(
        EvalDataset.owner_user_id == auid)) == 0
    assert db.scalar(select(func.count()).select_from(MemoryFact).where(
        MemoryFact.scope_type == "user", MemoryFact.scope_id == auid)) == 0
    assert _user_attr_count(db, EmbeddingModel, "owner_user_id", auid) == 0
    assert _user_attr_count(db, Secret, "owner_user_id", auid) == 0
    assert db.scalar(select(func.count()).select_from(SecretVersion).join(
        Secret, Secret.id == SecretVersion.secret_id).where(
        Secret.owner_user_id == auid)) == 0
    assert db.scalar(
        select(func.count()).select_from(SecretAccessEvent).join(
            Secret, Secret.id == SecretAccessEvent.secret_id).where(
            Secret.owner_user_id == auid)) == 0
    assert _user_attr_count(db, ConsentRecord, "user_id", auid) == 0
    assert _user_attr_count(db, RetentionPolicy, "user_id", auid) == 0
    assert _user_attr_count(db, DSRRequest, "user_id", auid) == 0
    assert db.scalar(select(func.count()).select_from(DSREvent).join(
        DSRRequest, DSRRequest.id == DSREvent.dsr_id).where(
        DSRRequest.user_id == auid)) == 0
    assert _user_attr_count(db, Membership, "user_id", auid) == 0
    assert _user_attr_count(db, Notification, "user_id", auid) == 0

    # --- anonymized (not deleted) attributions on surviving rows ---
    assert db.scalar(select(func.count()).select_from(SecurityAuditEvent).where(
        SecurityAuditEvent.actor_user_id == auid)) == 0
    assert db.scalar(select(func.count()).select_from(AuditLog).where(
        AuditLog.actor_user_id == auid)) == 0
    assert db.scalar(select(func.count()).select_from(Invitation).where(
        (Invitation.user_id == auid) | (Invitation.invited_by == auid))) == 0
    assert db.scalar(select(func.count()).select_from(PermissionSet).where(
        (PermissionSet.created_by == auid)
        | (PermissionSet.updated_by == auid))) == 0
    assert db.scalar(select(func.count()).select_from(DSRRequest).where(
        DSRRequest.decided_by == auid)) == 0
    assert db.scalar(select(func.count()).select_from(DSREvent).where(
        DSREvent.actor == auid)) == 0

    # --- org transfer-or-block success path: org survives, root moved to B --
    org = db.get(Organization, seed["org_id"])  # scheduler.py:219-268
    assert org is not None and org.root_user_id == buid
    assert db.get(User, buid) is not None  # fellow member untouched
    assert _user_attr_count(db, Membership, "user_id", buid) == 1

    # --- audit ok + every new counts key present with exact plane counts ----
    audits = db.scalars(
        select(PurgeAuditLog).where(PurgeAuditLog.deleted_user_id == auid)
    ).all()
    assert len(audits) == 1
    assert audits[0].result == "ok"
    counts = audits[0].counts
    for key in NEW_COUNT_KEYS:
        assert key in counts, key  # scheduler.py:643-693
    assert counts["agents"] == 1
    assert counts["agent_grants"] == 1
    assert counts["agent_runs"] == 1
    assert counts["knowledge_bases"] == 1
    assert counts["kb_points_dropped"] == 1
    assert counts["kb_objects_deleted"] == 1
    assert set(kb_dropped) == {"kb-test"}
    assert sum(len(v) for v in kb_dropped.values()) == 1
    assert counts["tools"] == 1
    assert counts["tool_invocations"] == 1
    assert counts["mcp_servers"] == 1
    assert counts["prompt_templates"] == 1
    assert counts["prompt_versions"] == 1
    assert counts["eval_datasets"] == 1
    assert counts["eval_items"] == 1
    assert counts["eval_runs"] == 1
    assert counts["memory_facts"] == 1
    assert counts["memory_points_dropped"] == 1
    assert mem_dropped == {"count": 1}
    assert counts["embedding_models"] == 1
    assert counts["secrets"] == 1
    assert counts["secret_versions"] == 1
    assert counts["secret_access_events"] == 1
    assert counts["consent_records"] == 1
    assert counts["retention_policies"] == 1
    assert counts["dsr_requests"] == 1
    assert counts["dsr_events"] == 1
    assert counts["dsr_attribution_anonymized"] == 2
    assert counts["org_memberships"] == 1
    assert counts["org_team_memberships"] == 1
    assert counts["org_membership_sets"] == 1
    assert counts["org_audit_anonymized"] == 1
    assert counts["org_attribution_anonymized"] == 4
    assert counts["notifications"] == 1
    assert counts["security_audit_anonymized"] == 1

    # --- final receipt mailed; address freed for re-registration ------------
    mails = [m for m in email_service.outbox if m["to"] == a["email"]]
    assert len(mails) == 1
    client.cookies.clear()
    assert client.post(
        "/auth/signup",
        json={"email": a["email"], "password": "Password123",
              "age_confirmed": True},
    ).status_code == 200


def test_purge_legal_hold_defers(
    client, db: Session, user_factory
) -> None:
    now = datetime.now(timezone.utc)
    # Per-user carve-out: append-only acceptance beats erasure (:725-737).
    d = user_factory("purge-carveout@tollma.ai")
    duid = uuid.UUID(d["id"])
    db.add(LegalAcceptance(
        user_id=duid, document_slug="terms", document_version="3",
        content_hash="sha256:" + "b" * 64, method="signup"))
    db.commit()
    _due(db, duid)

    scheduler._purge_due_accounts(db, now)  # :696
    db.expire_all()

    row = db.get(User, duid)
    assert row is not None and row.deletion_scheduled_for is not None
    assert db.scalars(
        select(PurgeAuditLog).where(PurgeAuditLog.deleted_user_id == duid)
    ).all() == []

    # Global hold gate: one active hold defers every due account (:717-719).
    e = user_factory("purge-hold@tollma.ai")
    euid = uuid.UUID(e["id"])
    db.add(LegalRequest(request_type="other", status="received",
                        claimant="court", hold_active=True))
    db.commit()
    assert scheduler._legal_hold_active(db) is True  # scheduler.py:774
    _due(db, euid)

    scheduler._purge_due_accounts(db, datetime.now(timezone.utc))
    db.expire_all()

    for uid in (duid, euid):
        kept = db.get(User, uid)
        assert kept is not None and kept.deletion_scheduled_for is not None
        assert db.scalars(
            select(PurgeAuditLog).where(PurgeAuditLog.deleted_user_id == uid)
        ).all() == []


def test_purge_sole_org_owner_blocked(
    client, db: Session, user_factory
) -> None:
    c = user_factory("purge-sole-owner@tollma.ai")
    cuid = uuid.UUID(c["id"])
    org = Organization(name=_tag("solo"), slug=_tag("solo"), root_user_id=cuid)
    db.add(org)
    db.flush()
    db.add(Membership(org_id=org.id, user_id=cuid))
    db.commit()
    org_id = org.id
    _due(db, cuid)

    scheduler._purge_due_accounts(db, datetime.now(timezone.utc))  # :696
    db.expire_all()

    # Failed closed: account + org + membership retained, actionable error.
    assert db.get(User, cuid) is not None
    assert db.get(Organization, org_id) is not None
    assert _user_attr_count(db, Membership, "user_id", cuid) == 1
    failed = db.scalars(
        select(PurgeAuditLog).where(PurgeAuditLog.deleted_user_id == cuid)
    ).all()
    assert len(failed) == 1
    assert failed[0].result == "failed"
    assert "sole owner" in (failed[0].error or "")  # scheduler.py:260-264


def test_purge_best_effort_backends_never_raise(
    db: Session, user_factory, tmp_path, monkeypatch
) -> None:
    """Real best-effort helpers degrade to PG-authoritative deletes.

    Qdrant/object stores are unreachable in TEST DB; these seams must never
    raise (scheduler.py:161-216). NEEDS-LIVE follow-up: a real vector
    round-trip against a live Qdrant + object store.
    """
    assert scheduler._drop_qdrant_points({"missing-coll": ["nope"]}, "test") == 0
    scheduler._delete_kb_object("kb://nope/missing.txt")  # missing_ok
    from tollms.services.gateway.attachments import delete_bytes

    delete_bytes("nope/missing.bin")  # never raises
    from tollms.services import memory_expiry

    assert memory_expiry.drop_fact_points(db, []) == 0


def test_purge_rollback_after_collect_preserves_disk_and_rows(
    db: Session, user_factory, tmp_path, monkeypatch
) -> None:
    """DB-08 rollback-after-collect: attachment paths are collected
    in-transaction (scheduler.py:783-790) but bytes are deleted only by the
    post-commit executor (scheduler.py:287-318). A LATE plane failure
    (secrets, :871) after collection + in-transaction deletes, followed by
    the caller rollback, must leave disk bytes and PG rows intact.

    Attachment only: no KB blob is seeded — the existing KB fixture
    (_seed_all_planes) uses a synthetic kb:// storage_uri that never hits
    disk, so it cannot prove the on-disk deferral; the attachment can.
    """
    from tollms.core.config import get_settings
    from tollms.services.gateway import attachments as attachment_engine

    user = user_factory("purge-rollback@tollma.ai")
    uid = uuid.UUID(user["id"])
    monkeypatch.setattr(get_settings(), "storage_dir", str(tmp_path / "uploads"))
    rel = attachment_engine.save_bytes(uid, "chat", "keep.txt", b"keep-bytes")
    att = Attachment(
        user_id=uid, conversation_id=None, filename="keep.txt",
        mime_type="text/plain", kind="document", file_size=10,
        storage_path=rel,
    )
    db.add(att)
    db.commit()
    att_id = att.id
    disk = attachment_engine.storage_root() / rel
    assert disk.read_bytes() == b"keep-bytes"

    def _boom(_db, _uid):
        raise RuntimeError("late plane boom")

    monkeypatch.setattr(scheduler, "_purge_secrets_plane", _boom)
    with pytest.raises(RuntimeError, match="late plane boom"):
        scheduler._purge_user_data(db, uid)  # never returns _post_commit
    db.rollback()
    db.expire_all()

    # Executor never ran: bytes survive on disk...
    assert disk.exists()
    assert disk.read_bytes() == b"keep-bytes"
    # ...and the in-transaction PG deletes rolled back with the caller.
    assert db.get(User, uid) is not None
    row = db.get(Attachment, att_id)
    assert row is not None and row.user_id == uid and row.storage_path == rel


def test_purge_executor_failure_still_commits_audit_and_receipt(
    db: Session, user_factory, monkeypatch
) -> None:
    """DB-08 executor failure: session revocation is the executor's last,
    best-effort step (scheduler.py:307-312). Patching the revoke helper it
    calls to raise must not propagate, undo the committed purge, or swallow
    the receipt: user gone, single PurgeAuditLog result="ok" persisted,
    send_account_purged still called (post-commit, scheduler.py:969-970).
    """
    from tollms.core import security as security_module

    user = user_factory("purge-executor-fail@tollma.ai")
    uid = uuid.UUID(user["id"])
    email = user["email"]

    async def _boom_revoke(_user_id):
        raise RuntimeError("revoke boom")

    monkeypatch.setattr(security_module, "revoke_all_user_sessions", _boom_revoke)
    sent: list[str] = []

    def _spy_send(to: str) -> bool:
        sent.append(to)
        return True

    monkeypatch.setattr("tollms.services.email.send_account_purged", _spy_send)
    _due(db, uid)

    # No exception propagates (implicit: reaching the asserts below).
    scheduler._purge_due_accounts(db, datetime.now(timezone.utc))  # :918
    db.expire_all()

    assert db.get(User, uid) is None
    audits = db.scalars(
        select(PurgeAuditLog).where(PurgeAuditLog.deleted_user_id == uid)
    ).all()
    assert len(audits) == 1
    assert audits[0].result == "ok"
    assert sent == [email]
