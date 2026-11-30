"""ACTIVE-literal regression (membership state predicates).

Baseline: ``Membership.state`` is stored lowercase (``MembershipState`` is a
str-enum with ``ACTIVE = "active"`` and every write path persists ``.value``).
Three owner-scope predicates compared against the UPPERCASE literal
``"ACTIVE"`` instead, so live members were invisible to agent scoping
(404 oracle):

- tollms/api/agents/service.py:75 (``_member_org_ids``)
- tollms/api/agents/service.py:89 (``_user_team_ids``)
- tollms/services/agents/membership.py:25 (``member_org_ids``)

``tollms/services/orgs/membership.py:58`` (``list_active_org_ids``) and the
canonical guard (``services/orgs/guards.py:288``) already used ``.value``;
they are pinned here as a regression net.

Why these tests catch the old bug (executed proof, not just reason): the
``test_guard_flags_*`` / ``test_bind_check_rejects_*`` negative controls feed
the exact pre-fix shape through the same helpers and assert they FAIL, so a
vacuous-green guard is impossible. The positive tests then assert the live
sources bind ``"active"``. No DB needed (stub session): SQLAlchemy
compilation proves the literal the database would filter on.

Limitation (stale-graphify note): the index was treated as stale; predicate
sites were located by direct source read only, no graphify results.
"""

import ast
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select

import tollms.api.agents.service as api_agents_service
import tollms.services.agents.membership as svc_agents_membership
import tollms.services.orgs.membership as svc_orgs_membership
from tollms.models.organization import Membership, MembershipState

PREDICATE_FILES = [
    Path(api_agents_service.__file__),
    Path(svc_agents_membership.__file__),
    Path(svc_orgs_membership.__file__),
]

# Exact pre-fix shape (uppercase literal in the WHERE clause).
OLD_LITERAL_SHAPE = '''
import uuid
from sqlalchemy import select
from tollms.models.organization import Membership

def _member_org_ids(db, user_id):
    return list(
        db.scalars(
            select(Membership.org_id).where(
                Membership.user_id == user_id,
                Membership.is_deleted.is_(False),
                Membership.state == "ACTIVE",
            )
        )
    )
'''


def test_membership_state_active_value_is_lowercase() -> None:
    """Storage contract: ACTIVE persists as lowercase 'active'."""
    assert MembershipState.ACTIVE.value == "active"


def _uppercase_state_compares(source: str, name: str) -> list[str]:
    """Locations comparing ``.state`` to the uppercase ``"ACTIVE"`` literal."""
    hits = []
    tree = ast.parse(source, filename=name)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare):
            continue
        operands = [node.left, *node.comparators]
        has_literal = any(
            isinstance(v, ast.Constant) and v.value == "ACTIVE" for v in operands
        )
        has_state = any(
            isinstance(v, ast.Attribute) and v.attr == "state" for v in operands
        )
        if has_literal and has_state:
            hits.append(f"{name}:{node.lineno}")
    return hits


def _uppercase_state_compares_in_file(path: Path) -> list[str]:
    return _uppercase_state_compares(path.read_text(), path.name)


@pytest.mark.parametrize(
    "path", PREDICATE_FILES, ids=lambda p: p.parent.name + "/" + p.name
)
def test_no_uppercase_active_state_literal(path: Path) -> None:
    """Fails on the old bug shape (e.g. service.py:75/89 pre-fix)."""
    hits = _uppercase_state_compares_in_file(path)
    assert not hits, f"uppercase ACTIVE literal misses stored rows: {hits}"


def test_guard_flags_old_uppercase_shape() -> None:
    """Negative control: the AST detector fires on the pre-fix shape."""
    hits = _uppercase_state_compares(OLD_LITERAL_SHAPE, "service.py")
    assert len(hits) == 1, f"detector must flag the old literal, got: {hits}"


class _StubDB:
    """Captures the WHERE clause; returns canned rows (filtering is SQL-side)."""

    def __init__(self, rows) -> None:
        self.statements = []
        self._rows = list(rows)

    def scalars(self, stmt):
        self.statements.append(stmt)
        return self._rows


def _assert_binds_lowercase_active(stmt) -> None:
    params = list(stmt.compile().params.values())
    assert "active" in params, f"predicate does not bind 'active': {params}"
    assert "ACTIVE" not in params, (
        f"uppercase 'ACTIVE' bind would miss stored rows: {params}"
    )


def test_bind_check_rejects_uppercase_literal() -> None:
    """Negative control: the bind assertion fails on the old literal."""
    old_stmt = select(Membership.org_id).where(Membership.state == "ACTIVE")
    with pytest.raises(AssertionError):
        _assert_binds_lowercase_active(old_stmt)


def test_services_member_org_ids_binds_lowercase_active() -> None:
    uid, oid = uuid.uuid4(), uuid.uuid4()
    db = _StubDB([oid])
    assert svc_agents_membership.member_org_ids(db, uid) == [oid]
    assert len(db.statements) == 1
    _assert_binds_lowercase_active(db.statements[0])


def test_api_member_org_ids_binds_lowercase_active() -> None:
    uid, oid = uuid.uuid4(), uuid.uuid4()
    db = _StubDB([oid])
    assert api_agents_service._member_org_ids(db, uid) == [oid]
    assert len(db.statements) == 1
    _assert_binds_lowercase_active(db.statements[0])


def test_api_user_team_ids_binds_lowercase_active() -> None:
    uid, tid = uuid.uuid4(), uuid.uuid4()
    db = _StubDB([tid])
    assert api_agents_service._user_team_ids(db, uid) == [tid]
    assert len(db.statements) == 1
    _assert_binds_lowercase_active(db.statements[0])


def test_orgs_list_active_org_ids_binds_lowercase_active() -> None:
    uid, oid = uuid.uuid4(), uuid.uuid4()
    db = _StubDB([oid])
    assert svc_orgs_membership.list_active_org_ids(db, uid) == {oid}
    assert len(db.statements) == 1
    _assert_binds_lowercase_active(db.statements[0])
# ---------------------------------------------------------------------------
# Swept-site extension (full remediation): 5 ORM `.value` sites + 3 raw-SQL
# lowercase sites + 1 documented out-of-scope site.
#
# ORM sites (Membership.state == MembershipState.ACTIVE.value):
# - tollms/services/agents/executor.py:874 (``_org_still_member``)
# - tollms/services/tools/mcp.py:117 (``_server_scope_ok``)
# - tollms/services/tools/registry.py:155 (``_org_member``)
# - tollms/api/kb/kbs.py:83 (``_member_org_ids``; .value at :89)
# - tollms/api/prompts/service.py:64 (``_member_org_ids``)
#
# Raw-SQL sites (models-import ban: services/evals/worker.py never imports
# models/ except scores, so the lowercase literal 'active' is the fix):
# - tollms/services/evals/worker.py:252 (``_active_member``)
# - tollms/services/evals/worker.py:316 (``_team_ids_of``)
# - tollms/services/evals/worker.py:371 (grant team-membership check)
#
# Out of scope (different domain, correctly left uppercase):
# - tollms/services/gateway/adapters/bedrock.py:332
#   (``p.get("status") == "ACTIVE"`` -- AWS inference-profile status, not
#   Membership.state)
# ---------------------------------------------------------------------------

import re

_SRC_ROOT = Path(__file__).resolve().parent.parent / "src"
if not _SRC_ROOT.is_dir():  # container layout (/app == backend/)
    _SRC_ROOT = Path("/app/src")

SWEPT_ORM_REL = [
    "tollms/services/agents/executor.py",
    "tollms/services/tools/mcp.py",
    "tollms/services/tools/registry.py",
    "tollms/api/kb/kbs.py",
    "tollms/api/prompts/service.py",
]
WORKER_REL = "tollms/services/evals/worker.py"
BEDROCK_REL = "tollms/services/gateway/adapters/bedrock.py"

_RAW_UPPER_RE = re.compile(r"""state\s*=\s*['"]ACTIVE['"]""")
_RAW_LOWER = "state = 'active'"

# Exact pre-fix raw-SQL shape (uppercase literal in the WHERE text).
OLD_RAW_SHAPE = (
    "SELECT 1 FROM memberships WHERE org_id = :org AND user_id = :user "
    "AND is_deleted = false AND state = 'ACTIVE' LIMIT 1"
)


def _read_src(rel: str) -> str:
    path = _SRC_ROOT / rel
    assert path.is_file(), f"swept site missing: {path}"
    return path.read_text()


def _raw_uppercase_hits(source: str) -> list[str]:
    return [m.group(0) for m in _RAW_UPPER_RE.finditer(source)]


def _assert_raw_binds_lowercase_active(sql: str) -> None:
    assert _RAW_LOWER in sql, f"raw SQL does not bind 'active': {sql!r}"
    assert not _RAW_UPPER_RE.search(sql), (
        f"uppercase 'ACTIVE' bind would miss stored rows: {sql!r}"
    )


@pytest.mark.parametrize("rel", SWEPT_ORM_REL, ids=lambda r: r)
def test_swept_orm_no_uppercase_active_state_literal(rel: str) -> None:
    """Swept ORM sites: no Membership.state == "ACTIVE" compare remains."""
    hits = _uppercase_state_compares(_read_src(rel), rel)
    assert not hits, f"uppercase ACTIVE literal misses stored rows: {hits}"


@pytest.mark.parametrize("rel", SWEPT_ORM_REL, ids=lambda r: r)
def test_swept_orm_uses_active_value(rel: str) -> None:
    """Swept ORM sites bind the enum value (``MembershipState.ACTIVE.value``)."""
    assert "MembershipState.ACTIVE.value" in _read_src(rel), (
        f"{rel} must persist/compare via MembershipState.ACTIVE.value"
    )


def test_swept_raw_no_uppercase_state_literal() -> None:
    """Worker raw SQL: no ``state = 'ACTIVE'`` remains (3 sites fixed)."""
    hits = _raw_uppercase_hits(_read_src(WORKER_REL))
    assert not hits, f"uppercase ACTIVE literal misses stored rows: {hits}"


def test_swept_raw_uses_lowercase_active() -> None:
    """Worker raw SQL binds lowercase 'active' at all three sites."""
    source = _read_src(WORKER_REL)
    count = source.count(_RAW_LOWER)
    assert count >= 3, (
        "expected >=3 state = 'active' sites (_active_member, _team_ids_of, "
        f"grant check), found {count}"
    )


def test_swept_raw_no_organization_model_import() -> None:
    """Worker keeps the models-import ban (reason for literal, not .value)."""
    source = _read_src(WORKER_REL)
    assert "tollms.models.organization" not in source, (
        "worker must stay ORM-agnostic (raw SQL + scores only)"
    )


def test_raw_guard_flags_old_uppercase_shape() -> None:
    """Negative control: the raw-SQL detector fires on the pre-fix shape."""
    hits = _raw_uppercase_hits(OLD_RAW_SHAPE)
    assert len(hits) == 1, f"detector must flag the old literal, got: {hits}"


def test_raw_bind_check_rejects_uppercase_literal() -> None:
    """Negative control: the raw bind assertion fails on the old literal."""
    with pytest.raises(AssertionError):
        _assert_raw_binds_lowercase_active(OLD_RAW_SHAPE)


def test_prompts_member_org_ids_binds_lowercase_active() -> None:
    """Behavioral (ORM pattern) on a swept site: prompts scope binds 'active'."""
    from tollms.api.prompts import service as prompts_service

    uid, oid = uuid.uuid4(), uuid.uuid4()
    db = _StubDB([oid])
    assert prompts_service._member_org_ids(db, uid) == [oid]
    assert len(db.statements) == 1
    _assert_binds_lowercase_active(db.statements[0])


class _StubExecuteDB:
    """Captures raw-SQL text; ``first()`` returns a hit (filtering is SQL-side)."""

    def __init__(self, hit: bool = True) -> None:
        self.texts: list[str] = []
        self._hit = hit

    def execute(self, stmt, params=None):
        self.texts.append(str(stmt))
        return self

    def first(self):
        return object() if self._hit else None


def test_worker_active_member_binds_lowercase_active() -> None:
    """Behavioral (raw-SQL pattern): worker membership check binds 'active'."""
    from tollms.services.evals import worker as evals_worker

    db = _StubExecuteDB(hit=True)
    assert evals_worker._active_member(db, uuid.uuid4(), uuid.uuid4()) is True
    assert len(db.texts) == 1
    _assert_raw_binds_lowercase_active(db.texts[0])
    assert evals_worker._active_member(
        _StubExecuteDB(hit=False), uuid.uuid4(), uuid.uuid4()
    ) is False


def test_bedrock_aws_status_literal_is_out_of_scope() -> None:
    """bedrock.py:332 stays uppercase: AWS status domain, not Membership.state."""
    source = _read_src(BEDROCK_REL)
    assert 'p.get("status") == "ACTIVE"' in source, (
        "bedrock AWS inference-profile status check must remain (sanity pin)"
    )
    assert not _uppercase_state_compares(source, BEDROCK_REL), (
        "bedrock must not compare Membership.state to an uppercase literal"
    )
    assert not _raw_uppercase_hits(source), (
        "bedrock must not filter membership rows on uppercase ACTIVE"
    )
