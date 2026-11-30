"""DUP-04 permission matrix: ACTIVE vs SUSPENDED vs REMOVED vs stranger.

Thin-facade proof over ``tollms.api.orgs.common.membership`` (public API):
auth gates use the LIVE predicate (ACTIVE + not-deleted); roster/history
keep their wider semantics. Every denial must be the 404 oracle
(NotFoundError) — never a 403 leak (ForbiddenError).
"""

import uuid

import pytest
from sqlalchemy.orm import Session

from tollms.api.orgs.common import membership as mem_api
from tollms.core.exceptions import ForbiddenError, NotFoundError
from tollms.models.organization import (
    Membership,
    MembershipPermissionSet,
    MembershipState,
    Organization,
    PermissionSet,
    PermissionSetPermission,
)
from tollms.models.user import User


def _mkuser(db: Session) -> uuid.UUID:
    u = User(email=f"m-{uuid.uuid4().hex[:8]}@tollma.ai")
    db.add(u)
    db.flush()
    return u.id


def _mkorg(db: Session, owner_id: uuid.UUID) -> Organization:
    org = Organization(
        name=f"O-{uuid.uuid4().hex[:6]}",
        slug=f"o-{uuid.uuid4().hex[:8]}",
        root_user_id=owner_id,
    )
    db.add(org)
    db.flush()
    return org


def _mkmen(db: Session, org_id, user_id, *, root=False,
           state=MembershipState.ACTIVE.value) -> Membership:
    m = Membership(org_id=org_id, user_id=user_id, is_root=root, state=state)
    db.add(m)
    db.flush()
    return m


def _grant(db: Session, org_id, mem: Membership, *codes: str) -> None:
    ps = PermissionSet(org_id=org_id, name=f"s-{uuid.uuid4().hex[:6]}")
    db.add(ps)
    db.flush()
    for c in codes:
        db.add(PermissionSetPermission(set_id=ps.id, code=c))
    db.add(MembershipPermissionSet(membership_id=mem.id, set_id=ps.id))
    db.flush()


def test_live_vs_any_roster_semantics(db: Session) -> None:
    owner, susp_u, rem_u = _mkuser(db), _mkuser(db), _mkuser(db)
    stranger = _mkuser(db)
    org = _mkorg(db, owner)
    _mkmen(db, org.id, owner, root=True)
    susp = _mkmen(db, org.id, susp_u, state=MembershipState.SUSPENDED.value)
    rem = _mkmen(db, org.id, rem_u, state=MembershipState.REMOVED.value)

    assert mem_api.get_live_membership(db, org.id, owner) is not None  # membership.py:26
    assert mem_api.get_live_membership(db, org.id, susp_u) is None  # membership.py:26
    assert mem_api.get_live_membership(db, org.id, rem_u) is None  # membership.py:26
    assert mem_api.get_live_membership(db, org.id, stranger) is None  # membership.py:26

    # Roster/history semantic: SUSPENDED/REMOVED still resolve via any-state read.
    assert mem_api.get_any_membership(db, org.id, susp_u).id == susp.id  # membership.py:31
    assert mem_api.get_any_membership(db, org.id, rem_u).id == rem.id  # membership.py:31
    assert mem_api.get_any_membership(db, org.id, stranger) is None  # membership.py:31


def test_require_org_member_404_oracle(db: Session) -> None:
    owner, susp_u, rem_u = _mkuser(db), _mkuser(db), _mkuser(db)
    stranger = _mkuser(db)
    org = _mkorg(db, owner)
    _mkmen(db, org.id, owner, root=True)
    _mkmen(db, org.id, susp_u, state=MembershipState.SUSPENDED.value)
    _mkmen(db, org.id, rem_u, state=MembershipState.REMOVED.value)

    mem_api.require_org_member(db, org.id, owner)  # membership.py:36
    for uid in (susp_u, rem_u, stranger):
        with pytest.raises(NotFoundError):  # membership.py:36; guards.py:361
            mem_api.require_org_member(db, org.id, uid)
    # 404-oracle preservation: denial type is NotFoundError, never ForbiddenError.
    try:
        mem_api.require_org_member(db, org.id, stranger)  # membership.py:36
        raise AssertionError("stranger must 404")
    except NotFoundError:
        pass
    except ForbiddenError:
        raise AssertionError("403 leak: stranger got ForbiddenError")


def test_require_org_perm_matrix(db: Session) -> None:
    root_u, ok_u, bare_u, susp_u = (_mkuser(db) for _ in range(4))
    org = _mkorg(db, root_u)
    root_m = _mkmen(db, org.id, root_u, root=True)
    ok_m = _mkmen(db, org.id, ok_u)
    bare_m = _mkmen(db, org.id, bare_u)
    susp_m = _mkmen(db, org.id, susp_u, state=MembershipState.SUSPENDED.value)
    _grant(db, org.id, ok_m, "Members.Read")
    _grant(db, org.id, susp_m, "Members.Read")

    mem_api.require_org_perm(db, org, root_m, root_u, "Members.Invite")  # membership.py:41
    mem_api.require_org_perm(db, org, ok_m, ok_u, "Members.Read")  # membership.py:41
    with pytest.raises(NotFoundError):  # membership.py:41 ungranted
        mem_api.require_org_perm(db, org, bare_m, bare_u, "Members.Read")
    with pytest.raises(NotFoundError):  # membership.py:41 suspended evaluates empty
        mem_api.require_org_perm(db, org, susp_m, susp_u, "Members.Read")


def test_require_org_perm_prereq_ladder(db: Session) -> None:
    root_u, u = _mkuser(db), _mkuser(db)
    org = _mkorg(db, root_u)
    _mkmen(db, org.id, root_u, root=True)
    m = _mkmen(db, org.id, u)
    # Mutation code held WITHOUT its read prerequisite: ladder denies with 404.
    _grant(db, org.id, m, "Providers.Create")
    with pytest.raises(NotFoundError):  # membership.py:41; guards.py:371
        mem_api.require_org_perm(db, org, m, u, "Providers.Create")
    # With the read prerequisite present the same mutation code passes.
    _grant(db, org.id, m, "Providers.Read")
    mem_api.require_org_perm(db, org, m, u, "Providers.Create")  # membership.py:41


def test_list_active_org_ids_only_active(db: Session) -> None:
    u = _mkuser(db)
    owners = [_mkuser(db) for _ in range(3)]
    org_a, org_b, org_c = (_mkorg(db, o) for o in owners)
    org_d = _mkorg(db, owners[0])
    _mkmen(db, org_a.id, u, state=MembershipState.ACTIVE.value)
    _mkmen(db, org_b.id, u, state=MembershipState.SUSPENDED.value)
    _mkmen(db, org_c.id, u, state=MembershipState.REMOVED.value)
    gone = _mkmen(db, org_d.id, u, state=MembershipState.ACTIVE.value)
    gone.is_deleted = True
    db.flush()

    assert mem_api.list_active_org_ids(db, u) == {org_a.id}  # membership.py:48


def test_soft_deleted_membership_invisible_to_both(db: Session) -> None:
    owner, u = _mkuser(db), _mkuser(db)
    org = _mkorg(db, owner)
    _mkmen(db, org.id, owner, root=True)
    m = _mkmen(db, org.id, u, state=MembershipState.ACTIVE.value)
    m.is_deleted = True
    db.flush()

    assert mem_api.get_live_membership(db, org.id, u) is None  # membership.py:26
    assert mem_api.get_any_membership(db, org.id, u) is None  # membership.py:31
    with pytest.raises(NotFoundError):  # membership.py:36
        mem_api.require_org_member(db, org.id, u)
    assert org.id not in mem_api.list_active_org_ids(db, u)  # membership.py:48
