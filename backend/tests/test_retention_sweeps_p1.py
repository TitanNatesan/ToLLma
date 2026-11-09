"""P1.1 retention sweeps: expiry/purge engines + scheduler wiring.

Expired vs non-expired for every sweep; reruns purge zero (idempotent).
"""

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from tollms.models.budgets import BudgetEvent, BudgetHold, BudgetPool
from tollms.models.kb import KbIngestJob
from tollms.models.privacy import RetentionPolicy
from tollms.models.prompt_logging import PromptLog
from tollms.services.budgets import holds as hold_engine
from tollms.services.budgets import pools as pools_engine
from tollms.services.jobs.scheduler import JOB_DEFS
from tollms.services.kb import sweeper as sweeper_engine
from tollms.services.prompt_logging import retention as retention_engine


def _past(days: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days)


def _log(db, **kw):
    kw.setdefault("input_cipher", "c-in")
    kw.setdefault("output_cipher", "c-out")
    row = PromptLog(**kw)
    db.add(row)
    db.commit()
    return row


# --- zero-retention retroactive pass ---

def test_zero_retention_expires_own_scope_only(db, user_factory) -> None:
    uid = uuid.UUID(user_factory("z-user@tollma.ai")["id"])
    other = uuid.UUID(user_factory("z-other@tollma.ai")["id"])
    db.add(RetentionPolicy(user_id=uid, data_category="prompt_logs",
                           zero_retention=True))
    db.commit()

    own = _log(db, user_id=uid)
    sealed = _log(db, user_id=uid, content_expired=True,
                  input_cipher=None, output_cipher=None)
    foreign = _log(db, user_id=other)

    assert retention_engine.expire_zero_retention_logs(db) == 1
    db.expire_all()  # bulk UPDATE bypasses the identity map
    assert db.get(PromptLog, own.id).content_expired is True
    assert db.get(PromptLog, own.id).input_cipher is None
    assert db.get(PromptLog, foreign.id).content_expired is False
    assert db.get(PromptLog, sealed.id).input_cipher is None
    # Idempotent: leftovers already sealed, rerun expires zero.
    assert retention_engine.expire_zero_retention_logs(db) == 0


def test_zero_retention_org_scope(db, client, user_factory) -> None:
    owner = user_factory("z-org@tollma.ai")
    uid = uuid.UUID(owner["id"])
    oid = uuid.UUID(client.post("/api/v1/orgs", json={
        "name": "Zero Org", "description": "t", "industry": "Tech"}).json()["id"])
    db.add(RetentionPolicy(org_id=oid, data_category="prompt_logs",
                           zero_retention=True))
    db.commit()

    org_row = _log(db, org_id=oid)
    personal_row = _log(db, user_id=uid)
    assert retention_engine.expire_zero_retention_logs(db) == 1
    db.expire_all()  # bulk UPDATE bypasses the identity map
    assert db.get(PromptLog, org_row.id).content_expired is True
    assert db.get(PromptLog, personal_row.id).content_expired is False


def test_zero_retention_ignores_other_categories(db, user_factory) -> None:
    uid = uuid.UUID(user_factory("z-cat@tollma.ai")["id"])
    db.add(RetentionPolicy(user_id=uid, data_category="messages",
                           zero_retention=True))
    db.commit()
    row = _log(db, user_id=uid)
    assert retention_engine.expire_zero_retention_logs(db) == 0
    assert db.get(PromptLog, row.id).content_expired is False


# --- budget hold / event retention ---

def test_purge_terminal_holds_expired_only(db, user_factory) -> None:
    uid = uuid.UUID(user_factory("h-user@tollma.ai")["id"])
    old_terminal, recent_terminal, old_open = [], None, None
    for status in ("settled", "refunded", "expired"):
        h = hold_engine.create_hold(db, scope_type="user", scope_id=uid,
                                    amount_usd="0.05")
        h.status = status
        h.created_at = _past(100)
        old_terminal.append(h)
    recent = hold_engine.create_hold(db, scope_type="user", scope_id=uid,
                                     amount_usd="0.05")
    recent.status = "settled"
    held = hold_engine.create_hold(db, scope_type="user", scope_id=uid,
                                   amount_usd="0.05")
    held.created_at = _past(100)
    db.commit()

    assert hold_engine.purge_terminal(db) == 3
    assert db.scalar(select(func.count()).select_from(BudgetHold)) == 2
    assert hold_engine.purge_terminal(db) == 0  # idempotent


def test_purge_old_events(db, user_factory) -> None:
    uid = uuid.UUID(user_factory("e-user@tollma.ai")["id"])
    pool = BudgetPool(scope_type="user", scope_id=uid, window="rolling",
                      limit_usd=100)
    db.add(pool)
    db.commit()
    old = BudgetEvent(pool_id=pool.id, kind="threshold_exceeded")
    db.add(old)
    db.commit()
    old.created_at = _past(200)
    fresh = BudgetEvent(pool_id=pool.id, kind="reset")
    db.add(fresh)
    db.commit()

    assert pools_engine.purge_old_events(db) == 1
    assert db.scalar(select(func.count()).select_from(BudgetEvent)) == 1
    assert pools_engine.purge_old_events(db) == 0


# --- kb terminal job purge ---

def _kb_with_doc(client, db, uid, email_tag="k"):
    from tollms.models.user import PlatformRole, User

    user = db.get(User, uuid.UUID(uid))
    user.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()
    model = client.post("/api/v1/embedding-models",
                        json={"model_key": f"e5-{email_tag}", "provider": "local",
                              "dimensions": 8, "status": "active"}).json()
    kb = client.post("/api/v1/kb", json={"name": f"kb-{email_tag}",
                                         "embedding_model_id": model["id"]}).json()
    files = {"file": ("doc.txt", b"hello kb", "text/plain")}
    up = client.post(f"/api/v1/kb/{kb['id']}/documents", files=files)
    assert up.status_code == 202, up.text
    return kb, up.json()


def test_purge_terminal_kb_jobs(db, client, user_factory) -> None:
    uid = user_factory("k-user@tollma.ai")["id"]
    kb, up = _kb_with_doc(client, db, uid)
    job = db.get(KbIngestJob, uuid.UUID(up["job_id"]))
    assert job is not None and job.kb_id == uuid.UUID(kb["id"])

    job.stage = "done"
    job.created_at = _past(40)
    live = KbIngestJob(doc_id=job.doc_id, kb_id=job.kb_id,
                       idempotency_key="live-key")
    db.add(live)
    db.commit()

    job_id, live_id = job.id, live.id
    assert sweeper_engine.purge_terminal_jobs(db) == 1
    db.expire_all()  # bulk DELETE bypasses the identity map
    assert db.get(KbIngestJob, job_id) is None
    assert db.get(KbIngestJob, live_id) is not None
    assert sweeper_engine.purge_terminal_jobs(db) == 0


# --- scheduler wiring ---

def test_scheduler_retention_and_worker_wiring() -> None:
    by_id = {j["id"]: j for j in JOB_DEFS}
    # All pre-existing jobs untouched.
    for expected in ("budget-holds", "provider-health", "usage-rollup",
                     "ops-cleanup", "account-deletion", "promptlog-cleanup",
                     "memory-sweep"):
        assert expected in by_id, f"missing job {expected}"
    purge = by_id["retention-purge"]
    assert purge["trigger"] == "interval" and purge["days"] == 1
    worker = by_id["eval-worker"]
    assert worker["trigger"] == "interval" and worker["minutes"] == 5
    for job in JOB_DEFS:
        assert callable(job["func"])
