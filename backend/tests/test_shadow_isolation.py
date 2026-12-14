"""N-05 shadow-test isolation proofs (tests only; no src changes).

Run isolated + serial (mandated):
    docker compose exec -T -e TOLLMS_TEST_DB=tollms_test_n05 platform-workspace \\
        python -m pytest tests/test_shadow_isolation.py -q

Proves:
(a) PG isolation -- a row written in THIS test DB is absent from a second
    TEST DB and (read-only probe) absent from the dev database.
(b) Valkey namespacing -- the suite runs on a non-zero Valkey DB (conftest
    forces VALKEY_DB=15); sampled gateway key builders carry the ``tollma:`` prefix;
    a distinctive test key on the test DB is invisible on dev DB 0. The
    test deletes ONLY its own key -- it never flushes shared Valkey.
(c) Idempotency-claim isolation -- the same idempotency key claimed in two
    TEST DB contexts yields two independent non-replay rows; same-scope
    replay still resolves inside each context (no cross-talk).

INVESTIGATION BASELINE (2026-12-13, read-only):
- PG: conftest ``_database`` (backend/tests/conftest.py:41-53) DROPs+CREATEs
  ``TOLLMS_TEST_DB`` (default ``tollms_test``) once per session and runs
  ``Base.metadata.create_all``; the ``db`` fixture truncates every table
  between tests. The dev database (``tollms`` = POSTGRES_DB) lives on the
  SAME postgres:17 server/cluster (compose ``postgres``). No per-test DBs:
  one DB per suite run unless TOLLMS_TEST_DB is overridden.
- Valkey: ONE shared instance (compose ``valkey``). Dev/live traffic uses
  DB 0 (``VALKEY_DB=0`` in .env); conftest (lines 12-13) forces
  ``VALKEY_DB=15`` when the env is 0, before any tollms import. The autouse
  flush (``cache_invalidate_sync("tollma:*")``) is SCAN+DEL scoped to the
  suite's own DB (manager.py:242-257). Every gateway key is
  ``tollma:<section>:<identifier>`` (services/cache/keys.py:9).
- Live edge :8101 (compose ``gateway``, Rust) + fallback :8103 (compose
  ``gateway-python-legacy``): same .env with NO per-service DB override
  (compose ``gateway`` pins only upstream URLs + VALKEY_HOST/PORT), so both
  share the DEV pg database AND dev Valkey DB 0 with live dev traffic;
  loopback-only ports. Historical ``gateway-rs`` / Rust-prefixed port var /
  ``rust-gateway`` profile names are retired (see
  docs/development/RUST_CUTOVER.md:16-24).
- No test asserted infra isolation before this file: test_audit_isolation,
  test_scope_isolation and test_idempotency_scoped_p1 are tenant-level
  checks WITHIN one TEST DB, not cross-DB/infra checks.

SHARING THAT CANNOT BE REMOVED AT TEST LEVEL (documented, not fixed):
- Shared PG server process + shared Valkey instance (logical separation
  only: database name / DB index, not a process/instance boundary).
- Shared dev database (``tollms``) and dev Valkey DB 0, including live dev
  keys and the shadow gateway's keys.
OPERATIONAL RULE pinned by these tests: test-only identities only --
``tollms_test_*`` databases, non-zero VALKEY_DB, uuid-distinctive ``tollma:``
keys with short TTLs; delete ONLY own keys (never SCAN+DEL/FLUSH outside
the suite DB); touch dev state read-only (SELECT/EXISTS) or not at all;
parallel runs MUST export private TOLLMS_TEST_DB + private VALKEY_DB.
"""

import os
import uuid

from sqlalchemy import create_engine, func, select


def _settings():
    from tollms.core.config import get_settings

    return get_settings()


def _pg_url(db_name: str) -> str:
    s = _settings()
    return (
        f"postgresql+psycopg://{s.postgres_user}:{s.postgres_password}"
        f"@{s.postgres_host}:{s.postgres_port}/{db_name}"
    )


def _ensure_scratch_db(name: str):
    """Create + migrate an empty TEST database. Caller must drop it."""
    from sqlalchemy import text

    from tollms.db.base import Base

    admin = create_engine(_pg_url("postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        conn.execute(text(f"CREATE DATABASE {name}"))
    admin.dispose()
    eng = create_engine(_pg_url(name))
    Base.metadata.create_all(eng)
    return eng


def _drop_scratch_db(name: str, eng) -> None:
    from sqlalchemy import text

    eng.dispose()
    admin = create_engine(_pg_url("postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))
    admin.dispose()


# --- (a) PG isolation --------------------------------------------------------


def test_pg_test_db_isolated_from_other_test_db_and_dev(db) -> None:
    from tollms.models.user import User

    s = _settings()
    test_name = os.environ.get("TOLLMS_TEST_DB", "tollms_test")
    assert test_name != s.postgres_db, "suite must never run inside the dev database"
    marker = f"n05-shadow-{uuid.uuid4().hex}@tollma.ai"
    db.add(User(email=marker))
    db.commit()
    own = db.scalar(select(func.count()).select_from(User).where(User.email == marker))
    assert own == 1

    scratch = f"tollms_test_n05_b_{uuid.uuid4().hex[:8]}"
    eng = _ensure_scratch_db(scratch)
    try:
        with eng.connect() as conn:
            other = conn.execute(
                select(func.count()).select_from(User).where(User.email == marker)
            ).scalar()
        assert other == 0, "TEST DBs leak rows into each other"
        dev = create_engine(_pg_url(s.postgres_db))  # dev DB: read-only probe
        try:
            with dev.connect() as conn:
                dev_n = conn.execute(
                    select(func.count()).select_from(User).where(User.email == marker)
                ).scalar()
            assert dev_n == 0, "test marker leaked into the dev database"
        finally:
            dev.dispose()
    finally:
        _drop_scratch_db(scratch, eng)


# --- (b) Valkey namespacing --------------------------------------------------


def test_valkey_suite_db_is_never_dev_db() -> None:
    from tollms.services.cache import client as cache_client

    s = _settings()
    assert s.valkey_db != 0, "tests must never run on dev Valkey DB 0"
    # The exact client the conftest flush uses is pinned to the suite DB.
    assert cache_client._params()["db"] == s.valkey_db


def test_valkey_gateway_keys_namespaced_and_test_key_absent_on_dev() -> None:
    import redis

    from tollms.services.cache import keys as cache_keys

    s = _settings()
    pid = uuid.uuid4()
    samples = [
        cache_keys.provider(pid),
        cache_keys.provider_models(pid),
        cache_keys.model(pid),
        cache_keys.conversation(pid),
        cache_keys.session("sess"),
        cache_keys.user_sessions(pid),
        cache_keys.share_lookup("tok"),
        cache_keys.key_tombstone("h"),
        cache_keys.gateway_response("h"),
        cache_keys.budget(pid),
        cache_keys.virtual_key(pid),
        cache_keys.metrics_counter("m"),
        cache_keys.section_pattern("provider"),
        cache_keys.analytics_pattern(pid),
        cache_keys.search_pattern(pid),
        cache_keys.LOCK_OUTBOX_RELAY,
    ]
    assert samples, "key registry has no builders to pin"
    assert all(k.startswith("tollma:") for k in samples), samples

    kw = dict(
        host=s.valkey_host,
        port=s.valkey_port,
        password=s.valkey_password or None,
        decode_responses=True,
        socket_timeout=5,
    )
    assert s.valkey_db != 0
    test_r = redis.Redis(db=s.valkey_db, **kw)
    assert test_r.ping(), "test Valkey DB unreachable -- isolation unprovable"
    marker = f"tollma:shadow-n05:{uuid.uuid4().hex}"
    assert test_r.set(marker, "1", ex=120)
    try:
        found = set(test_r.scan_iter(match="tollma:shadow-n05:*", count=100))
        assert marker in found
        dev_r = redis.Redis(db=0, **kw)  # dev DB: read-only probe, NEVER written
        try:
            assert dev_r.exists(marker) == 0, "test key visible on dev Valkey DB 0"
        finally:
            dev_r.close()
    finally:
        test_r.delete(marker)  # own key only; never flush shared Valkey
        test_r.close()


# --- (c) idempotency-claim isolation -----------------------------------------


def _owner(db, email: str):
    from tollms.models.user import User

    user = User(email=email)
    db.add(user)
    db.commit()
    return user.id


def _agent(db, owner):
    from tollms.models.agents import Agent, AgentVersion

    agent = Agent(owner_user_id=owner, name=f"n05-{uuid.uuid4().hex[:8]}")
    db.add(agent)
    db.flush()
    version = AgentVersion(
        agent_id=agent.id, version_no=1, instructions="be helpful",
        model_config={}, memory_config={}, execution_limits={},
        status="published", created_by=owner,
    )
    db.add(version)
    db.commit()
    return agent, version


def test_idempotency_claims_isolated_across_test_dbs(db) -> None:
    from sqlalchemy.orm import sessionmaker

    from tollms.services.agents import executor as ex

    key = f"n05-claim-{uuid.uuid4().hex[:12]}"
    owner_a = _owner(db, f"n05-a-{uuid.uuid4().hex}@tollma.ai")
    agent_a, version_a = _agent(db, owner_a)
    base_a = dict(
        agent_id=agent_a.id, agent_version_id=version_a.id,
        owner_user_id=owner_a, owner_org_id=None,
        initiated_by_user_id=owner_a, trace_id="tr_n05_a",
    )
    run_a, replay_a = ex.create_run(db, **base_a, idempotency_key=key)
    assert replay_a is False

    scratch = f"tollms_test_n05_claim_{uuid.uuid4().hex[:8]}"
    eng = _ensure_scratch_db(scratch)
    try:
        sb = sessionmaker(bind=eng)()
        try:
            owner_b = _owner(sb, f"n05-b-{uuid.uuid4().hex}@tollma.ai")
            agent_b, version_b = _agent(sb, owner_b)
            base_b = dict(
                agent_id=agent_b.id, agent_version_id=version_b.id,
                owner_user_id=owner_b, owner_org_id=None,
                initiated_by_user_id=owner_b, trace_id="tr_n05_b",
            )
            run_b, replay_b = ex.create_run(sb, **base_b, idempotency_key=key)
            assert replay_b is False, "cross-DB claim replayed -- contexts talk"
            assert run_b["id"] != run_a["id"]
            same_b, replay_b2 = ex.create_run(sb, **base_b, idempotency_key=key)
            assert replay_b2 is True and same_b["id"] == run_b["id"]
        finally:
            sb.close()
    finally:
        _drop_scratch_db(scratch, eng)

    # Context A still replays its own row (untouched by context B).
    same_a, replay_a2 = ex.create_run(db, **base_a, idempotency_key=key)
    assert replay_a2 is True and same_a["id"] == run_a["id"]
