"""Org usage ledger reads (aggregates only — never prompts or responses).

Single fact table: the canonical ``usage_ledger`` (PostgreSQL financial
authority). Legacy ``request_logs`` / ``api_request_logs`` stay compatibility
projections; these reads never touch them.
"""

import uuid
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tollms.core.exceptions import NotFoundError
from tollms.models.accounting import UsageLedger
from tollms.models.api_key import ApiKey
from tollms.models.guardrail import GuardrailTrigger
from tollms.models.organization import Membership, TeamMembership
from tollms.models.provider import Provider
from tollms.models.registered_model import AIModel
from tollms.models.user import User
from tollms.services.orgs.guards import (
    ORG_NOT_FOUND as _ORG_NOT_FOUND,
    member_org as _member_org,
    parse_time as _parse_time,
    live_membership as _live_membership,
    parse_uuid as _parse_uuid,
    effective_permissions,
)
from tollms.services.orgs.teams import get_team
from tollms.api.orgs.schemas import (
    AnalyticsDayPoint,
    AnalyticsKeyRow,
    AnalyticsModelRow,
    AnalyticsOverview,
    AnalyticsProviderRow,
    AnalyticsTeamRow,
    AnalyticsTotals,
    AnalyticsUserRow,
    MemberAnalytics,
    MemberAnalyticsKeyRow,
    MemberAnalyticsTrendPoint,
)


def org_analytics_overview(db: Session, caller_id: uuid.UUID,
                           org_id: uuid.UUID, *, from_: str | None = None,
                           to_: str | None = None, team_id: str | None = None,
                           key_id: str | None = None) -> AnalyticsOverview:
    """Org usage overview. Gates: ACTIVE membership + Analytics.ViewUsage
    (strangers denied as 404). Cost fields are included only when the caller
    also holds Analytics.ViewCost, else null. ?from=/?to= bound created_at as
    ISO dates/datetimes (malformed is 422; absent = lifetime). ?team_id=
    scopes every section to users on that team's roster — a documented
    approximation (membership, not per-request team tagging); missing or
    foreign teams are 404. ?key_id= scopes to one org gateway key (foreign or
    missing keys are 404); malformed UUIDs are 422."""
    org, mem = _member_org(db, org_id, caller_id)
    perms = effective_permissions(db, org_id, caller_id)
    if "Analytics.ViewUsage" not in perms and not mem.is_root:
        raise NotFoundError(_ORG_NOT_FOUND)
    show_cost = bool(mem.is_root or "Analytics.ViewCost" in perms)

    from_dt = _parse_time(from_, "from")
    to_dt = _parse_time(to_, "to", end_of_day=True)
    roster: set[uuid.UUID] | None = None
    if team_id is not None:
        tid = _parse_uuid(team_id, "team_id")
        assert tid is not None
        get_team(db, org_id, tid)
        roster = set(r[0] for r in db.execute(
            select(Membership.user_id)
            .join(TeamMembership, TeamMembership.membership_id == Membership.id)
            .where(TeamMembership.team_id == tid, Membership.is_deleted.is_(False))
        ).all())
    kid = _parse_uuid(key_id, "key_id")
    if kid is not None:
        key = db.get(ApiKey, kid)
        if key is None or key.org_id != org_id:
            raise NotFoundError("api key not found")

    extra: list = []
    if from_dt is not None:
        extra.append(UsageLedger.created_at >= from_dt)
    if to_dt is not None:
        extra.append(UsageLedger.created_at <= to_dt)
    if roster is not None:
        extra.append(UsageLedger.user_id.in_(roster))
    if kid is not None:
        extra.append(UsageLedger.api_key_id == kid)
    base = [UsageLedger.organization_id == org_id, UsageLedger.status == "success", *extra]

    def _money(value) -> Decimal | None:
        return Decimal(str(value or 0)) if show_cost else None

    row = db.execute(
        select(
            func.count(UsageLedger.id),
            func.coalesce(func.sum(UsageLedger.total_tokens), 0),
            func.coalesce(func.sum(UsageLedger.total_cost), 0),
        ).where(*base)
    ).one()
    totals = AnalyticsTotals(
        requests=int(row[0] or 0),
        tokens=int(row[1] or 0),
        cost=_money(row[2]),
    )

    day_bucket = func.date_trunc("day", UsageLedger.created_at)
    by_day = [
        AnalyticsDayPoint(
            date=str(day.date() if hasattr(day, "date") else day),
            requests=int(reqs or 0),
            tokens=int(toks or 0),
            cost=_money(cost),
        )
        for day, reqs, toks, cost in db.execute(
            select(
                day_bucket,
                func.count(UsageLedger.id),
                func.coalesce(func.sum(UsageLedger.total_tokens), 0),
                func.coalesce(func.sum(UsageLedger.total_cost), 0),
            ).where(*base).group_by(day_bucket).order_by(day_bucket)
        ).all()
    ]

    model_label = func.coalesce(UsageLedger.model, AIModel.model_id, AIModel.name, "unknown")
    by_model = [
        AnalyticsModelRow(
            model=str(label or "unknown"),
            requests=int(reqs or 0),
            tokens=int(toks or 0),
            cost=_money(cost),
        )
        for label, reqs, toks, cost in sorted(
            db.execute(
                select(
                    model_label,
                    func.count(UsageLedger.id),
                    func.coalesce(func.sum(UsageLedger.total_tokens), 0),
                    func.coalesce(func.sum(UsageLedger.total_cost), 0),
                )
                .select_from(UsageLedger)
                .outerjoin(AIModel, AIModel.id == UsageLedger.model_id)
                .where(*base)
                .group_by(model_label)
            ).all(),
            key=lambda r: -(r[1] or 0),
        )
    ]

    provider_label = func.coalesce(UsageLedger.provider, Provider.name, "unknown")
    by_provider = [
        AnalyticsProviderRow(
            provider=str(label or "unknown"),
            requests=int(reqs or 0),
            tokens=int(toks or 0),
            cost=_money(cost),
        )
        for label, reqs, toks, cost in sorted(
            db.execute(
                select(
                    provider_label,
                    func.count(UsageLedger.id),
                    func.coalesce(func.sum(UsageLedger.total_tokens), 0),
                    func.coalesce(func.sum(UsageLedger.total_cost), 0),
                )
                .select_from(UsageLedger)
                .outerjoin(Provider, Provider.id == UsageLedger.provider_id)
                .where(*base)
                .group_by(provider_label)
            ).all(),
            key=lambda r: -(r[1] or 0),
        )
    ]

    by_user_map: dict[str | None, dict] = {}
    for uid, reqs, toks, cost in db.execute(
        select(
            UsageLedger.user_id,
            func.count(UsageLedger.id),
            func.coalesce(func.sum(UsageLedger.total_tokens), 0),
            func.coalesce(func.sum(UsageLedger.total_cost), 0),
        ).where(*base).group_by(UsageLedger.user_id)
    ).all():
        key = str(uid) if uid else None
        cell = by_user_map.setdefault(key, {"requests": 0, "tokens": 0, "cost": Decimal("0")})
        cell["requests"] += int(reqs or 0)
        cell["tokens"] += int(toks or 0)
        cell["cost"] += Decimal(str(cost or 0))
    by_user: list[AnalyticsUserRow] = []
    for uid_str, cell in sorted(by_user_map.items(), key=lambda kv: -kv[1]["requests"]):
        uid = uuid.UUID(uid_str) if uid_str else None
        user = db.get(User, uid) if uid else None
        live = _live_membership(db, org_id, uid) is not None if uid is not None else False
        by_user.append(AnalyticsUserRow(
            user_id=uid, email=user.email if user else None,
            removed_badge=bool(uid is not None and not live),
            requests=cell["requests"], tokens=cell["tokens"], cost=_money(cell["cost"]),
        ))

    key_rows = db.execute(
        select(
            UsageLedger.api_key_id,
            func.count(UsageLedger.id),
            func.coalesce(func.sum(UsageLedger.total_tokens), 0),
            func.coalesce(func.sum(UsageLedger.total_cost), 0),
        ).where(*base, UsageLedger.api_key_id.is_not(None))
        .group_by(UsageLedger.api_key_id)
    ).all()
    key_names: dict[uuid.UUID, str] = {}
    if key_rows:
        key_names = {
            k.id: k.name for k in db.execute(
                select(ApiKey).where(
                    ApiKey.id.in_([r[0] for r in key_rows]),
                    ApiKey.is_deleted.is_(False),
                )
            ).scalars().all()
        }
    by_key = [
        AnalyticsKeyRow(
            key_id=kid_, key_name=key_names.get(kid_), requests=int(reqs or 0),
            tokens=int(toks or 0), cost=_money(cost),
        )
        for kid_, reqs, toks, cost in sorted(key_rows, key=lambda r: -(r[1] or 0))
    ]
    by_team: list[AnalyticsTeamRow] = []

    rel = db.execute(select(
        func.count(UsageLedger.id),
        func.count(UsageLedger.id).filter(UsageLedger.status == "success"),
        func.coalesce(func.sum(UsageLedger.cache_read_tokens), 0),
        func.coalesce(func.sum(UsageLedger.prompt_tokens), 0),
    ).where(UsageLedger.organization_id == org_id, *extra)).one()
    total_requests = int(rel[0] or 0)
    successful_requests = int(rel[1] or 0)
    cache_read = int(rel[2] or 0)
    input_tokens = int(rel[3] or 0)
    success_rate = (100.0 * successful_requests / total_requests) if total_requests else None
    cache_base = input_tokens + cache_read
    cache_hit_rate = (100.0 * cache_read / cache_base) if cache_base else None

    return AnalyticsOverview(
        totals=totals, by_day=by_day, by_model=by_model,
        by_provider=by_provider, by_user=by_user,
        by_team=by_team, by_key=by_key,
        successful_requests=successful_requests, total_requests=total_requests,
        success_rate=success_rate, cache_read_tokens=cache_read,
        input_tokens=input_tokens, cache_hit_rate=cache_hit_rate,
    )


def member_analytics(db: Session, caller_id: uuid.UUID, org_id: uuid.UUID,
                     member_id: uuid.UUID, *, from_: str | None = None,
                     to_: str | None = None) -> MemberAnalytics:
    """One member's org-scoped usage from the canonical usage_ledger.
    Permission gates match the org overview; target needs a membership row
    (active or not — revoked history retained); strangers are 404 oracles."""
    org, mem = _member_org(db, org_id, caller_id)
    perms = effective_permissions(db, org_id, caller_id)
    if "Analytics.ViewUsage" not in perms and not mem.is_root:
        raise NotFoundError(_ORG_NOT_FOUND)
    show_cost = bool(mem.is_root or "Analytics.ViewCost" in perms)

    known = db.scalar(select(Membership.id).where(
        Membership.org_id == org_id, Membership.user_id == member_id))
    if known is None:
        raise NotFoundError(_ORG_NOT_FOUND)

    from_dt = _parse_time(from_, "from")
    to_dt = _parse_time(to_, "to", end_of_day=True)
    base = [UsageLedger.organization_id == org_id, UsageLedger.user_id == member_id]
    if from_dt is not None:
        base.append(UsageLedger.created_at >= from_dt)
    if to_dt is not None:
        base.append(UsageLedger.created_at <= to_dt)

    def _money(value) -> Decimal | None:
        return Decimal(str(value or 0)) if show_cost else None

    row = db.execute(select(
        func.count(UsageLedger.id),
        func.count(UsageLedger.id).filter(UsageLedger.status == "success"),
        func.count(UsageLedger.id).filter(UsageLedger.status == "failed"),
        func.coalesce(func.sum(UsageLedger.prompt_tokens), 0),
        func.coalesce(func.sum(UsageLedger.completion_tokens), 0),
        func.coalesce(func.sum(UsageLedger.total_tokens), 0),
        func.coalesce(func.sum(UsageLedger.cache_read_tokens), 0),
        func.coalesce(func.sum(UsageLedger.cache_write_tokens), 0),
        func.coalesce(func.sum(UsageLedger.total_cost), 0),
        func.max(UsageLedger.created_at),
    ).where(*base)).one()

    requests = int(row[0] or 0)
    succeeded = int(row[1] or 0)
    failed = int(row[2] or 0)
    input_tokens = int(row[3] or 0)
    output_tokens = int(row[4] or 0)
    total_tokens = int(row[5] or 0)
    cache_read = int(row[6] or 0)
    cache_write = int(row[7] or 0)
    total = Decimal(str(row[8] or 0))
    last_activity = row[9]

    blocked_filters = [GuardrailTrigger.org_id == org_id,
                       GuardrailTrigger.user_id == member_id,
                       GuardrailTrigger.action == "blocked"]
    if from_dt is not None:
        blocked_filters.append(GuardrailTrigger.created_at >= from_dt)
    if to_dt is not None:
        blocked_filters.append(GuardrailTrigger.created_at <= to_dt)
    blocked = int(db.scalar(select(func.count(GuardrailTrigger.id)).where(
        *blocked_filters)) or 0)

    model_label = func.coalesce(UsageLedger.model, AIModel.model_id, AIModel.name, "unknown")
    by_model = [
        AnalyticsModelRow(
            model=str(label or "unknown"),
            requests=int(reqs or 0),
            tokens=int(toks or 0),
            cost=_money(cost),
        )
        for label, reqs, toks, cost in sorted(
            db.execute(
                select(
                    model_label,
                    func.count(UsageLedger.id),
                    func.coalesce(func.sum(UsageLedger.total_tokens), 0),
                    func.coalesce(func.sum(UsageLedger.total_cost), 0),
                )
                .select_from(UsageLedger)
                .outerjoin(AIModel, AIModel.id == UsageLedger.model_id)
                .where(*base)
                .group_by(model_label)
            ).all(),
            key=lambda r: -(r[1] or 0),
        )
    ]

    provider_label = func.coalesce(UsageLedger.provider, Provider.name, "unknown")
    by_provider = [
        AnalyticsProviderRow(
            provider=str(label or "unknown"),
            requests=int(reqs or 0),
            tokens=int(toks or 0),
            cost=_money(cost),
        )
        for label, reqs, toks, cost in sorted(
            db.execute(
                select(
                    provider_label,
                    func.count(UsageLedger.id),
                    func.coalesce(func.sum(UsageLedger.total_tokens), 0),
                    func.coalesce(func.sum(UsageLedger.total_cost), 0),
                )
                .select_from(UsageLedger)
                .outerjoin(Provider, Provider.id == UsageLedger.provider_id)
                .where(*base)
                .group_by(provider_label)
            ).all(),
            key=lambda r: -(r[1] or 0),
        )
    ]

    key_map: dict[uuid.UUID, dict] = {}
    for key_id_value, reqs, toks, cost in db.execute(
        select(
            UsageLedger.api_key_id,
            func.count(UsageLedger.id),
            func.coalesce(func.sum(UsageLedger.total_tokens), 0),
            func.coalesce(func.sum(UsageLedger.total_cost), 0),
        ).where(*base, UsageLedger.api_key_id.is_not(None))
        .group_by(UsageLedger.api_key_id)
    ).all():
        cell = key_map.setdefault(
            key_id_value, {"requests": 0, "tokens": 0, "cost": Decimal("0")}
        )
        cell["requests"] += int(reqs or 0)
        cell["tokens"] += int(toks or 0)
        cell["cost"] += Decimal(str(cost or 0))
    if key_map:
        org_key_ids = set(db.scalars(
            select(ApiKey.id).where(
                ApiKey.id.in_(list(key_map)), ApiKey.org_id == org_id
            )
        ).all())
        key_map = {k: cell for k, cell in key_map.items() if k in org_key_ids}
    key_names: dict[uuid.UUID, str] = {}
    if key_map:
        key_names = {
            k.id: k.name for k in db.execute(
                select(ApiKey).where(
                    ApiKey.id.in_(list(key_map)), ApiKey.is_deleted.is_(False)
                )
            ).scalars().all()
        }
    by_key = [
        MemberAnalyticsKeyRow(
            key_id=kid, key_name=key_names.get(kid),
            requests=cell["requests"], tokens=cell["tokens"], cost=_money(cell["cost"]),
        )
        for kid, cell in sorted(key_map.items(), key=lambda kv: -kv[1]["requests"])
    ]

    day_bucket = func.date_trunc("day", UsageLedger.created_at)
    trend = [
        MemberAnalyticsTrendPoint(
            bucket=str(day.date() if hasattr(day, "date") else day),
            requests=int(reqs or 0),
            tokens=int(toks or 0),
            cost=_money(cost),
        )
        for day, reqs, toks, cost in db.execute(
            select(
                day_bucket,
                func.count(UsageLedger.id),
                func.coalesce(func.sum(UsageLedger.total_tokens), 0),
                func.coalesce(func.sum(UsageLedger.total_cost), 0),
            ).where(*base).group_by(day_bucket).order_by(day_bucket)
        ).all()
    ]

    last_model: str | None = None
    last_key: str | None = None
    if last_activity is not None:
        latest = db.execute(
            select(UsageLedger.model_label, ApiKey.name)
            .outerjoin(
                ApiKey,
                (ApiKey.id == UsageLedger.api_key_id) & (ApiKey.is_deleted.is_(False)),
            )
            .where(*base)
            .order_by(UsageLedger.created_at.desc())
            .limit(1)
        ).first()
        if latest is not None:
            last_model = latest[0]
            last_key = latest[1]

    return MemberAnalytics(
        user_id=member_id, requests=requests, succeeded=succeeded, failed=failed,
        blocked=blocked, input_tokens=input_tokens, output_tokens=output_tokens,
        total_tokens=total_tokens, cache_read_tokens=cache_read,
        cache_write_tokens=cache_write, total_cost=_money(total),
        avg_cost_per_request=(total / requests if show_cost and requests else None),
        by_model=by_model, by_provider=by_provider, by_key=by_key, trend=trend,
        last_activity=last_activity.isoformat() if last_activity is not None else None,
        last_model=last_model, last_key=last_key)
