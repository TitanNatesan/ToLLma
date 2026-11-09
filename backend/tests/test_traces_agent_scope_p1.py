"""P1.3 agent-scoped traces: filtering, grant gates, read-side redaction."""

import uuid

import pytest

from tollms.api.traces import service as trace_service
from tollms.core.exceptions import NotFoundError, ValidationError
from tollms.models.agents import Agent, AgentGrant
from tollms.models.tracing import Span, Trace
from tollms.services.tracing import inspector as inspector_engine
from tollms.services.tracing import recorder as recorder_engine


def _agent(db, **kw):
    kw.setdefault("name", f"ag-{uuid.uuid4().hex[:8]}")
    agent = Agent(**kw)
    db.add(agent)
    db.commit()
    return agent


def _trace(db, scope_type, scope_id, root_kind="agent_run",
           status="succeeded", trace_id=None):
    row = Trace(trace_id=trace_id or f"tr_{uuid.uuid4().hex[:16]}",
                scope_type=scope_type, scope_id=scope_id,
                root_kind=root_kind, status=status)
    db.add(row)
    db.commit()
    return row


def _span(db, trace_id, span_id=None, kind="model", **kw):
    row = Span(span_id=span_id or f"sp_{uuid.uuid4().hex[:8]}",
               trace_id=trace_id, kind=kind, **kw)
    db.add(row)
    db.commit()
    return row


# --- scope validation ---

def test_bad_scope_rejected(db, user_factory) -> None:
    uid = uuid.UUID(user_factory("t-bad@tollma.ai")["id"])
    with pytest.raises(ValidationError):
        trace_service.list_traces(db, uid, "team", uid)
    with pytest.raises(ValueError):
        recorder_engine.SpanRecorder(store=None).start_trace(
            scope_type="team", scope_id="x", root_kind="chat")


# --- agent filtering + grant gates ---

def test_agent_scope_filters_to_agent(db, user_factory) -> None:
    owner = uuid.UUID(user_factory("t-owner@tollma.ai")["id"])
    agent = _agent(db, owner_user_id=owner)
    mine = _trace(db, "agent", agent.id)
    _trace(db, "user", owner)  # other scopes never leak in
    other_agent = _agent(db, owner_user_id=owner)
    _trace(db, "agent", other_agent.id)

    rows = trace_service.list_traces(db, owner, "agent", agent.id)
    assert [r["trace_id"] for r in rows] == [mine.trace_id]


def test_agent_scope_owner_and_runner_grant(db, user_factory) -> None:
    owner = uuid.UUID(user_factory("t-grant-owner@tollma.ai")["id"])
    runner = uuid.UUID(user_factory("t-runner@tollma.ai")["id"])
    stranger = uuid.UUID(user_factory("t-stranger@tollma.ai")["id"])
    agent = _agent(db, owner_user_id=owner)
    trace = _trace(db, "agent", agent.id)
    db.add(AgentGrant(agent_id=agent.id, grantee_user_id=runner,
                      role="runner"))
    db.commit()

    assert trace_service.list_traces(db, runner, "agent", agent.id)
    detail = trace_service.get_trace(db, runner, "agent", agent.id,
                                     trace.trace_id)
    assert detail["trace"]["trace_id"] == trace.trace_id
    # Stranger (no grant, not owner): 404 oracle on list and detail.
    with pytest.raises(NotFoundError):
        trace_service.list_traces(db, stranger, "agent", agent.id)
    with pytest.raises(NotFoundError):
        trace_service.get_trace(db, stranger, "agent", agent.id,
                                trace.trace_id)


def test_agent_scope_cross_org_denied(db, user_factory) -> None:
    from tollms.models.organization import (
        Membership, MembershipState, Organization)

    owner = uuid.UUID(user_factory("t-org-owner@tollma.ai")["id"])
    outsider = uuid.UUID(user_factory("t-org-stranger@tollma.ai")["id"])
    org = Organization(name="Trace Org",
                       slug=f"trace-org-{uuid.uuid4().hex[:8]}",
                       root_user_id=owner)
    db.add(org)
    db.flush()
    db.add(Membership(org_id=org.id, user_id=owner, is_root=True,
                      state=MembershipState.ACTIVE.value))
    db.commit()
    agent = _agent(db, owner_org_id=org.id)
    trace = _trace(db, "agent", agent.id)

    # Org member reads fine; non-member gets the 404 oracle.
    assert trace_service.list_traces(db, owner, "agent", agent.id)
    with pytest.raises(NotFoundError):
        trace_service.list_traces(db, outsider, "agent", agent.id)
    with pytest.raises(NotFoundError):
        trace_service.get_trace(db, outsider, "agent", agent.id,
                                trace.trace_id)


def test_agent_scope_missing_agent_404(db, user_factory) -> None:
    uid = uuid.UUID(user_factory("t-missing@tollma.ai")["id"])
    with pytest.raises(NotFoundError):
        trace_service.list_traces(db, uid, "agent", uuid.uuid4())


# --- redaction ---

def test_inspector_scrubs_body_keys() -> None:
    dirty = {"span_id": "sp1", "trace_id": "tr1", "kind": "model",
             "latency_ms": 3, "input_text": "secret prompt",
             "output_text": "secret answer", "tokens": {"in": 1}}
    clean = inspector_engine.scrub_span(dirty)
    assert clean == {"span_id": "sp1", "trace_id": "tr1", "kind": "model",
                     "latency_ms": 3, "tokens": {"in": 1}}


def test_get_trace_never_returns_bodies(db, user_factory) -> None:
    owner = uuid.UUID(user_factory("t-redact@tollma.ai")["id"])
    agent = _agent(db, owner_user_id=owner)

    class _DirtyStore:
        def fetch_trace(self, scope_type, scope_id, trace_id):
            return {"trace_id": trace_id, "scope_type": scope_type,
                    "scope_id": scope_id, "root_kind": "agent_run",
                    "status": "succeeded"}

        def fetch_spans(self, scope_type, scope_id, trace_id):
            return [{"span_id": "sp1", "trace_id": trace_id, "kind": "llm",
                     "prompt_text": "leaked?", "tokens": {"in": 2}}]

    detail = trace_service.get_trace(db, owner, "agent", agent.id, "tr_x",
                                     store=_DirtyStore())
    assert detail["spans"][0]["span"] == {
        "span_id": "sp1", "trace_id": "tr_x", "kind": "llm",
        "tokens": {"in": 2}}


def test_span_rows_carry_refs_only(db, user_factory) -> None:
    owner = uuid.UUID(user_factory("t-refs@tollma.ai")["id"])
    agent = _agent(db, owner_user_id=owner)
    trace = _trace(db, "agent", agent.id)
    _span(db, trace.trace_id, latency_ms=5, tokens={"in": 1, "out": 2},
          cost_usd=0.001, error_code=None)

    detail = trace_service.get_trace(db, owner, "agent", agent.id,
                                     trace.trace_id)
    assert detail["span_count"] == 1
    span = detail["spans"][0]["span"]
    assert span["latency_ms"] == 5 and span["tokens"] == {"in": 1, "out": 2}
    assert "input_cipher" not in span and "output_cipher" not in span


# --- router: agent scope reachable, oracle preserved ---

def test_router_agent_scope_and_oracle(client, db, user_factory) -> None:
    owner = user_factory("t-router@tollma.ai")
    agent = _agent(db, owner_user_id=uuid.UUID(owner["id"]))
    trace = _trace(db, "agent", agent.id)

    r = client.get("/api/v1/traces",
                   params={"scope_type": "agent", "scope_id": str(agent.id)})
    assert r.status_code == 200, r.text
    assert [t["trace_id"] for t in r.json()["items"]] == [trace.trace_id]

    r = client.get(f"/api/v1/traces/{trace.trace_id}",
                   params={"scope_type": "agent",
                           "scope_id": str(agent.id)})
    assert r.status_code == 200, r.text

    user_factory("t-router-stranger@tollma.ai")  # now authed as stranger
    assert client.get("/api/v1/traces", params={
        "scope_type": "agent", "scope_id": str(agent.id)}).status_code == 404


def test_team_grant_flows_through_service_team_ids(db, user_factory) -> None:
    """Grant UX: a team runner grant authorizes agent-scoped trace reads
    once the caller's team ids are passed (router passes them)."""
    from sqlalchemy import select as _select

    from tollms.models.organization import (
        Membership, MembershipState, Organization, Team, TeamMembership)

    owner = uuid.UUID(user_factory("t-team-owner@tollma.ai")["id"])
    runner = uuid.UUID(user_factory("t-team-runner@tollma.ai")["id"])
    org = Organization(name="Trace Team Org",
                       slug=f"trace-team-{uuid.uuid4().hex[:8]}",
                       root_user_id=runner)
    db.add(org)
    db.flush()
    db.add(Membership(org_id=org.id, user_id=runner, is_root=True,
                      state=MembershipState.ACTIVE.value))
    db.flush()
    team = Team(org_id=org.id, name="runners")
    db.add(team)
    db.flush()
    mem = db.scalars(_select(Membership).where(
        Membership.org_id == org.id,
        Membership.user_id == runner)).one()
    db.add(TeamMembership(team_id=team.id, membership_id=mem.id))
    # Personal agent: the runner is neither owner nor org-visible.
    agent = _agent(db, owner_user_id=owner)
    trace = _trace(db, "agent", agent.id)
    db.add(AgentGrant(agent_id=agent.id, grantee_team_id=team.id,
                      role="runner"))
    db.commit()

    # Without team ids the runner is a stranger: 404 oracle.
    with pytest.raises(NotFoundError):
        trace_service.get_trace(db, runner, "agent", agent.id,
                                trace.trace_id)
    # With team ids (what the router now passes) the grant authorizes.
    detail = trace_service.get_trace(db, runner, "agent", agent.id,
                                     trace.trace_id, team_ids=(team.id,))
    assert detail["trace"]["trace_id"] == trace.trace_id
