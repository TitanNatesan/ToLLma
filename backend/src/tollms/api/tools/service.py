"""Tools + MCP servers feature service.

Routers stay thin; transports, validation, egress, and approvals live in
``services.tools``. Owner scoping mirrors agents: personal rows bind the
caller, org rows need an ACTIVE membership (404-oracle otherwise). Secret
scope checks reuse ``api.agents.service.get_secret`` — no duplicate logic.
"""

from __future__ import annotations

import base64
import logging
import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tollms.api.tools.schemas import (
    CredentialIn,
    McpServerIn,
    McpServerPatch,
    TestInvokeIn,
    ToolIn,
    ToolPatch,
)
from tollms.core.exceptions import (
    ApplicationException,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from tollms.models.tools import McpServer, Tool, ToolCredential

logger = logging.getLogger(__name__)


def _require_org_root(db: Session, org_id: uuid.UUID, user_id: uuid.UUID,
                      not_found: str) -> None:
    from tollms.services.orgs.membership import require_org_root

    require_org_root(db, org_id, user_id, not_found=not_found)


def _audit_org(db: Session, owner_org_id: uuid.UUID | None,
               actor_user_id: uuid.UUID, action: str, **target) -> None:
    if owner_org_id is None:
        return
    from tollms.services.orgs.audit import audit as _audit

    _audit(db, owner_org_id, actor_user_id, action, **target)


# --- scope + paging ----------------------------------------------------------

def _scope_check_tool(db: Session, tool: Tool, user_id: uuid.UUID) -> None:
    if tool.owner_user_id is not None:
        if tool.owner_user_id != user_id:
            raise NotFoundError("tool not found")
        return
    from tollms.api.orgs.common.guards import _member_org

    _member_org(db, tool.owner_org_id, user_id)


def get_tool(db: Session, tool_id: uuid.UUID, user_id: uuid.UUID) -> Tool:
    tool = db.get(Tool, tool_id)
    if tool is None or tool.is_deleted:
        raise NotFoundError("tool not found")
    _scope_check_tool(db, tool, user_id)
    return tool


def _scope_check_server(db: Session, server: McpServer,
                        user_id: uuid.UUID) -> None:
    if server.owner_user_id is not None:
        if server.owner_user_id != user_id:
            raise NotFoundError("mcp server not found")
        return
    from tollms.api.orgs.common.guards import _member_org

    _member_org(db, server.owner_org_id, user_id)


def _require_tool_editor(db: Session, tool: Tool,
                         user_id: uuid.UUID) -> None:
    """Owner gate for sensitive tool ops (risk-lowering, credential binding,
    mutations, test-invoke). Personal rows require the owner; org rows require
    organization-root authority (404-oracle for everyone else)."""
    if tool.owner_user_id is not None:
        if tool.owner_user_id != user_id:
            raise NotFoundError("tool not found")
        return
    _require_org_root(db, tool.owner_org_id, user_id, "tool not found")


def _require_server_editor(db: Session, server: McpServer,
                           user_id: uuid.UUID) -> None:
    if server.owner_user_id is not None:
        if server.owner_user_id != user_id:
            raise NotFoundError("mcp server not found")
        return
    _require_org_root(db, server.owner_org_id, user_id, "mcp server not found")


def _secret_scope_ok(secret, *, owner_user_id, owner_org_id) -> None:
    """Same-scope rule for secret bindings: the secret's owner scope must
    equal the tool/server's owner scope. Unknown ids stay 404 (via the
    caller's get_*); cross-scope binds are 422, mirroring agent bindings."""
    if secret.owner_user_id is not None:
        ok = (owner_user_id is not None
              and secret.owner_user_id == owner_user_id)
    else:
        ok = (owner_org_id is not None
              and secret.owner_org_id == owner_org_id)
    if not ok:
        raise ValidationError("secret binding crosses owner scope")


def get_server(db: Session, server_id: uuid.UUID,
               user_id: uuid.UUID) -> McpServer:
    server = db.get(McpServer, server_id)
    if server is None or server.is_deleted:
        raise NotFoundError("mcp server not found")
    _scope_check_server(db, server, user_id)
    return server


def _decode_cursor(cursor: str | None):
    if not cursor:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        created_s, row_id = raw.split("|", 1)
        return datetime.fromisoformat(created_s), uuid.UUID(row_id)
    except (ValueError, TypeError):
        raise ValidationError("invalid cursor") from None


def _encode_cursor(created_at: datetime, row_id: uuid.UUID) -> str:
    return base64.urlsafe_b64encode(
        f"{created_at.isoformat()}|{row_id}".encode()).decode()


def _page(stmt, db: Session, model, limit: int, cursor: str | None):
    decoded = _decode_cursor(cursor)
    if decoded is not None:
        created_at, row_id = decoded
        stmt = stmt.where((model.created_at < created_at)
                          | ((model.created_at == created_at)
                             & (model.id < row_id)))
    limit = min(max(limit, 1), 200)
    rows = list(db.scalars(
        stmt.order_by(model.created_at.desc(),
                      model.id.desc()).limit(limit + 1)))
    next_cursor = (_encode_cursor(rows[limit - 1].created_at,
                                  rows[limit - 1].id)
                   if len(rows) > limit else None)
    return rows[:limit], next_cursor


def _owner(db: Session, owner_org_id: uuid.UUID | None,
           user_id: uuid.UUID) -> tuple[uuid.UUID | None,
                                        uuid.UUID | None]:
    if owner_org_id is None:
        return user_id, None
    _require_org_root(db, owner_org_id, user_id, "organization not found")
    return None, owner_org_id


def _same_owner_scope(owner_user_id: uuid.UUID | None,
                      owner_org_id: uuid.UUID | None,
                      *, other_user_id: uuid.UUID | None,
                      other_org_id: uuid.UUID | None) -> bool:
    if owner_user_id is not None:
        return other_user_id == owner_user_id and other_org_id is None
    return other_org_id == owner_org_id and other_user_id is None


# --- tools --------------------------------------------------------------------

def _read_tool(tool: Tool) -> dict:
    return {
        "id": tool.id, "name": tool.name, "kind": tool.kind,
        "schema": tool.schema_, "timeout_s": tool.timeout_s,
        "max_concurrency": tool.max_concurrency, "risk": tool.risk,
        "approval_required": tool.approval_required,
        "has_credential": tool.credential is not None,
        "endpoint": tool.endpoint,
        "mcp_server_id": tool.mcp_server_id,
        "owner_org_id": tool.owner_org_id,
        "created_at": tool.created_at, "updated_at": tool.updated_at,
    }


def create_tool(db: Session, data: ToolIn, user_id: uuid.UUID) -> dict:
    owner_user_id, owner_org_id = _owner(db, data.owner_org_id, user_id)
    server_id = None
    if data.kind == "mcp":
        if data.mcp_server_id is None:
            raise ValidationError("mcp tools require mcp_server_id")
        server = get_server(db, data.mcp_server_id, user_id)
        if not _same_owner_scope(
                owner_user_id, owner_org_id,
                other_user_id=server.owner_user_id,
                other_org_id=server.owner_org_id):
            raise ValidationError("mcp server binding crosses owner scope")
        server_id = data.mcp_server_id
    elif data.mcp_server_id is not None:
        raise ValidationError("http tools must not set mcp_server_id")
    if not isinstance(data.schema_, dict):
        raise ValidationError("tool schema must be an object")
    endpoint = (data.endpoint or "").strip() or None
    if endpoint is not None:
        from tollms.services.tools import security as security_engine

        security_engine.assert_url_allowed(endpoint)
    tool = Tool(owner_user_id=owner_user_id, owner_org_id=owner_org_id,
                kind=data.kind, name=data.name.strip(), endpoint=endpoint,
                mcp_server_id=server_id, schema_=data.schema_,
                timeout_s=data.timeout_s,
                max_concurrency=data.max_concurrency, risk=data.risk,
                approval_required=data.approval_required)
    db.add(tool)
    try:
        db.flush()
        _audit_org(db, owner_org_id, user_id, "tool.created",
                   tool_id=str(tool.id), name=tool.name, kind=tool.kind,
                   risk=tool.risk)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ConflictError(
            "a tool with this name already exists in this scope") from None
    db.refresh(tool)
    return _read_tool(tool)


def list_tools(db: Session, user_id: uuid.UUID, *,
               owner_org_id: uuid.UUID | None = None,
               limit: int = 50, cursor: str | None = None):
    from tollms.services.agents.membership import member_org_ids

    stmt = select(Tool).where(Tool.is_deleted.is_(False))
    if owner_org_id is not None:
        from tollms.api.orgs.common.guards import _member_org

        _member_org(db, owner_org_id, user_id)
        stmt = stmt.where(Tool.owner_org_id == owner_org_id)
    else:
        org_ids = member_org_ids(db, user_id)
        if org_ids:
            stmt = stmt.where((Tool.owner_user_id == user_id)
                              | (Tool.owner_org_id.in_(org_ids)))
        else:
            stmt = stmt.where(Tool.owner_user_id == user_id)
    rows, next_cursor = _page(stmt, db, Tool, limit, cursor)
    out = []
    for row in rows:
        try:
            _scope_check_tool(db, row, user_id)
            out.append(_read_tool(row))
        except NotFoundError:
            continue
    return out, next_cursor


def patch_tool(db: Session, tool_id: uuid.UUID, data: ToolPatch,
               user_id: uuid.UUID) -> dict:
    tool = get_tool(db, tool_id, user_id)
    _require_tool_editor(db, tool, user_id)
    if data.name is not None and data.name.strip() != tool.name:
        tool.name = data.name.strip()
    if data.timeout_s is not None:
        tool.timeout_s = data.timeout_s
    if data.max_concurrency is not None:
        tool.max_concurrency = data.max_concurrency
    if data.risk is not None:
        tool.risk = data.risk
    if data.approval_required is not None:
        tool.approval_required = data.approval_required
    if "endpoint" in data.model_fields_set:
        endpoint = (data.endpoint or "").strip() or None
        if endpoint is not None:
            from tollms.services.tools import security as security_engine

            security_engine.assert_url_allowed(endpoint)
        tool.endpoint = endpoint
    try:
        _audit_org(db, tool.owner_org_id, user_id, "tool.updated",
                   tool_id=str(tool.id), name=tool.name, risk=tool.risk)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ConflictError(
            "a tool with this name already exists in this scope") from None
    db.refresh(tool)
    return _read_tool(tool)


def delete_tool(db: Session, tool_id: uuid.UUID, user_id: uuid.UUID) -> None:
    tool = get_tool(db, tool_id, user_id)
    _require_tool_editor(db, tool, user_id)
    tool.is_deleted = True
    from datetime import timezone

    tool.deleted_at = datetime.now(timezone.utc)
    tool.deleted_by = user_id
    _audit_org(db, tool.owner_org_id, user_id, "tool.deleted",
               tool_id=str(tool.id), name=tool.name)
    db.commit()


def bind_credential(db: Session, tool_id: uuid.UUID, data: CredentialIn,
                    user_id: uuid.UUID) -> dict:
    from tollms.api.agents import service as agents_service

    tool = get_tool(db, tool_id, user_id)
    _require_tool_editor(db, tool, user_id)
    secret = agents_service.get_secret(db, data.secret_id, user_id)
    _secret_scope_ok(secret, owner_user_id=tool.owner_user_id,
                     owner_org_id=tool.owner_org_id)
    existing = db.scalar(select(ToolCredential).where(
        ToolCredential.tool_id == tool.id))
    if existing is not None:
        existing.secret_id = data.secret_id
    else:
        db.add(ToolCredential(tool_id=tool.id, secret_id=data.secret_id))
    try:
        _audit_org(db, tool.owner_org_id, user_id, "tool.credential_bound",
                   tool_id=str(tool.id), secret_id=str(data.secret_id))
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("credential binding failed") from exc
    db.refresh(tool)
    return _read_tool(tool)


def test_invoke(db: Session, tool_id: uuid.UUID, data: TestInvokeIn,
                user_id: uuid.UUID, *, transport=None) -> dict:
    from tollms.services.tools import registry as registry_engine

    tool = get_tool(db, tool_id, user_id)
    _require_tool_editor(db, tool, user_id)
    try:
        result = registry_engine.invoke(
            db, tool.id, data.args, invoked_by=user_id,
            org_id=tool.owner_org_id, endpoint=data.endpoint,
            transport=transport)
    except ApplicationException:
        raise
    except Exception:
        # Generic message only: transport/URL text would echo the target
        # endpoint (or DNS detail) back to the caller.
        logger.warning("tools: test-invoke failed", exc_info=True)
        raise ValidationError("tool invoke failed") from None
    if tool.owner_org_id is not None:
        _audit_org(db, tool.owner_org_id, user_id, "tool.test_invoked",
                   tool_id=str(tool.id), status=result.status)
        db.commit()
    return {
        "tool_id": tool.id, "status": result.status,
        "output": result.output, "approval_id": result.approval_id,
        "latency_ms": result.latency_ms, "error_code": result.error_code,
    }


# --- mcp servers -----------------------------------------------------------------

def _read_server(server: McpServer) -> dict:
    return {
        "id": server.id, "name": server.name, "base_url": server.base_url,
        "transport": server.transport, "has_secret": server.secret_id is not None,
        "timeout_s": server.timeout_s, "owner_org_id": server.owner_org_id,
        "created_at": server.created_at, "updated_at": server.updated_at,
    }


def create_server(db: Session, data: McpServerIn,
                  user_id: uuid.UUID) -> dict:
    from tollms.services.tools import security as security_engine

    try:
        security_engine.assert_url_allowed(data.base_url)
    except ForbiddenError:
        raise
    except Exception as exc:
        raise ValidationError(f"invalid base_url: {exc}") from exc
    owner_user_id, owner_org_id = _owner(db, data.owner_org_id, user_id)
    if data.secret_id is not None:
        from tollms.api.agents import service as agents_service

        _secret_scope_ok(
            agents_service.get_secret(db, data.secret_id, user_id),
            owner_user_id=owner_user_id, owner_org_id=owner_org_id)
    server = McpServer(owner_user_id=owner_user_id, owner_org_id=owner_org_id,
                       name=data.name.strip(), base_url=data.base_url,
                       transport=data.transport, secret_id=data.secret_id,
                       timeout_s=data.timeout_s)
    db.add(server)
    try:
        db.flush()
        _audit_org(db, owner_org_id, user_id, "mcp_server.created",
                   server_id=str(server.id), name=server.name)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ConflictError(
            "a server with this name already exists in this scope") from None
    db.refresh(server)
    return _read_server(server)


def list_servers(db: Session, user_id: uuid.UUID, *,
                 owner_org_id: uuid.UUID | None = None,
                 limit: int = 50, cursor: str | None = None):
    from tollms.services.agents.membership import member_org_ids

    stmt = select(McpServer).where(McpServer.is_deleted.is_(False))
    if owner_org_id is not None:
        from tollms.api.orgs.common.guards import _member_org

        _member_org(db, owner_org_id, user_id)
        stmt = stmt.where(McpServer.owner_org_id == owner_org_id)
    else:
        org_ids = member_org_ids(db, user_id)
        if org_ids:
            stmt = stmt.where((McpServer.owner_user_id == user_id)
                              | (McpServer.owner_org_id.in_(org_ids)))
        else:
            stmt = stmt.where(McpServer.owner_user_id == user_id)
    rows, next_cursor = _page(stmt, db, McpServer, limit, cursor)
    out = []
    for row in rows:
        try:
            _scope_check_server(db, row, user_id)
            out.append(_read_server(row))
        except NotFoundError:
            continue
    return out, next_cursor


def patch_server(db: Session, server_id: uuid.UUID, data: McpServerPatch,
                 user_id: uuid.UUID) -> dict:
    from tollms.services.tools import security as security_engine

    server = get_server(db, server_id, user_id)
    _require_server_editor(db, server, user_id)
    if data.name is not None and data.name.strip() != server.name:
        server.name = data.name.strip()
    if data.base_url is not None and data.base_url != server.base_url:
        security_engine.assert_url_allowed(data.base_url)
        server.base_url = data.base_url
    if data.timeout_s is not None:
        server.timeout_s = data.timeout_s
    try:
        _audit_org(db, server.owner_org_id, user_id, "mcp_server.updated",
                   server_id=str(server.id), name=server.name)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ConflictError(
            "a server with this name already exists in this scope") from None
    db.refresh(server)
    return _read_server(server)


def delete_server(db: Session, server_id: uuid.UUID,
                  user_id: uuid.UUID) -> None:
    from datetime import timezone

    server = get_server(db, server_id, user_id)
    _require_server_editor(db, server, user_id)
    live_tools = db.scalar(select(func.count(Tool.id)).where(
        Tool.mcp_server_id == server.id, Tool.is_deleted.is_(False))) or 0
    if live_tools:
        raise ConflictError("server still has registered tools")
    server.is_deleted = True
    server.deleted_at = datetime.now(timezone.utc)
    server.deleted_by = user_id
    _audit_org(db, server.owner_org_id, user_id, "mcp_server.deleted",
               server_id=str(server.id), name=server.name)
    db.commit()


def discover_server(db: Session, server_id: uuid.UUID, user_id: uuid.UUID,
                    *, transport=None) -> list[dict]:
    """Discovery → registration over an injected (mock) or live transport."""
    from tollms.services.tools import mcp as mcp_engine

    server = get_server(db, server_id, user_id)
    _require_server_editor(db, server, user_id)
    secret: str | None = None
    if server.secret_id is not None:
        from tollms.services.secrets import resolution as secrets_engine

        row = db.get(secrets_engine.Secret, server.secret_id)
        if row is None or row.is_deleted:
            raise NotFoundError("secret not found")
        secrets_engine.assert_secret_scope(
            row, owner_user_id=server.owner_user_id,
            owner_org_id=server.owner_org_id)
        secret = secrets_engine.resolve_secret_material(
            db, secret_id=server.secret_id, actor_user_id=user_id,
            purpose={"action": "mcp_discover",
                     "mcp_server_id": str(server.id)})
    if transport is None:
        transport = mcp_engine.HttpxMcpTransport(
            server.base_url, secret=secret,
            timeout_s=float(server.timeout_s))
    candidates = mcp_engine.discover(transport)
    tools = mcp_engine.register_discovered(db, server=server,
                                           candidates=candidates)
    if server.owner_org_id is not None:
        _audit_org(db, server.owner_org_id, user_id, "mcp_server.discovered",
                   server_id=str(server.id), tool_count=len(tools))
        db.commit()
    return [{"tool_id": tool.id, "name": tool.name,
             "kind": tool.kind} for tool in tools]


# --- approvals (policy-enforcing decide; agent-runs endpoints stay as-is) -----------

def decide_approval(db: Session, approval_id: uuid.UUID, user_id: uuid.UUID,
                    *, approved: bool, note: str | None = None) -> dict:
    """Scope-check the run, then decide under the no-self-approve rule."""
    from tollms.api.agent_runs import service as runs_service
    from tollms.models.agents import AgentApproval as ApprovalModel
    from tollms.services.tools import approvals as approvals_engine

    approval = db.get(ApprovalModel, approval_id)
    if approval is None:
        raise NotFoundError("approval not found")
    teams = runs_service.caller_team_ids(db, user_id)
    run_scope = runs_service.get_run_or_404(
        db, approval.run_id, user_id, teams)
    runs_service.authorize_approval_decider(
        db, run_scope, user_id, teams)
    run = approvals_engine.decide(
        db, approval_id=approval_id, decider_user_id=user_id,
        approved=approved, note=note,
        is_admin=approvals_engine.is_platform_admin(db, user_id))
    if run is None:
        raise NotFoundError("approval not found")
    return run
