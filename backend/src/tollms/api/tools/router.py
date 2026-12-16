"""Tool + MCP server routes: CRUD, discovery, test-invoke, approval decide.

Router only: auth deps, request/response shapes. Business logic lives in
the feature service, engines in ``services.tools`` / ``services.secrets``.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from tollms.api.agent_runs.schemas import RunOut
from tollms.api.tools import service
from tollms.api import rate_limits
from tollms.api.tools.schemas import (
    ApprovalDecisionIn,
    CredentialIn,
    DiscoveredToolRead,
    InvocationRead,
    McpServerIn,
    McpServerPatch,
    McpServerRead,
    TestInvokeIn,
    ToolIn,
    ToolPatch,
    ToolRead,
)
from tollms.core.deps import get_db
from tollms.core.security import require_active_user
from tollms.models.user import User

router = APIRouter(prefix="/api/v1/tools", tags=["tools"])
mcp_router = APIRouter(prefix="/api/v1/mcp-servers", tags=["mcp-servers"])


# --- tools ---------------------------------------------------------------

@router.post("", response_model=ToolRead, status_code=201)
def create_tool(
    data: ToolIn, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.mutation("tools:create")),
) -> ToolRead:
    row = service.create_tool(db, data, user.id)
    return ToolRead(**row)


@router.get("", response_model=list[ToolRead])
def list_tools(
    response: Response, owner_org_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = None, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> list[ToolRead]:
    rows, next_cursor = service.list_tools(
        db, user.id, owner_org_id=owner_org_id, limit=limit, cursor=cursor)
    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor
    return [ToolRead(**row) for row in rows]


@router.get("/{tool_id}", response_model=ToolRead)
def get_tool(
    tool_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> ToolRead:
    row = service._read_tool(service.get_tool(db, tool_id, user.id))
    return ToolRead(**row)


@router.patch("/{tool_id}", response_model=ToolRead)
def patch_tool(
    tool_id: uuid.UUID, data: ToolPatch,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.mutation("tools:update")),
) -> ToolRead:
    row = service.patch_tool(db, tool_id, data, user.id)
    return ToolRead(**row)


@router.delete("/{tool_id}", status_code=204)
def delete_tool(
    tool_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("tools:delete")),
) -> None:
    service.delete_tool(db, tool_id, user.id)


@router.post("/{tool_id}/credential", response_model=ToolRead)
def bind_credential(
    tool_id: uuid.UUID, data: CredentialIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("tools:credential")),
) -> ToolRead:
    row = service.bind_credential(db, tool_id, data, user.id)
    return ToolRead(**row)


@router.post("/{tool_id}/test-invoke", response_model=InvocationRead)
def test_invoke(
    tool_id: uuid.UUID, data: TestInvokeIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("tools:test-invoke")),
) -> InvocationRead:
    return InvocationRead(**service.test_invoke(db, tool_id, data, user.id))


@router.post("/approvals/{approval_id}/approve", response_model=RunOut,
             summary="Approve a parked tool call (no self-approval)")
def approve_gate(approval_id: uuid.UUID, data: ApprovalDecisionIn,
                 db: Session = Depends(get_db),
                 user: User = Depends(require_active_user),
                 _: None = Depends(rate_limits.high_risk("tools:approval"))) -> RunOut:
    return RunOut(**service.decide_approval(
        db, approval_id, user.id, approved=True, note=data.comment))


@router.post("/approvals/{approval_id}/reject", response_model=RunOut,
             summary="Reject a parked tool call (no self-approval)")
def reject_gate(approval_id: uuid.UUID, data: ApprovalDecisionIn,
                db: Session = Depends(get_db),
                user: User = Depends(require_active_user),
                _: None = Depends(rate_limits.high_risk("tools:approval"))) -> RunOut:
    return RunOut(**service.decide_approval(
        db, approval_id, user.id, approved=False, note=data.comment))


# --- mcp servers ---------------------------------------------------------

@mcp_router.post("", response_model=McpServerRead, status_code=201)
def create_server(
    data: McpServerIn, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.mutation("mcp:create")),
) -> McpServerRead:
    return McpServerRead(**service.create_server(db, data, user.id))


@mcp_router.get("", response_model=list[McpServerRead])
def list_servers(
    response: Response, owner_org_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = None, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> list[McpServerRead]:
    rows, next_cursor = service.list_servers(
        db, user.id, owner_org_id=owner_org_id, limit=limit, cursor=cursor)
    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor
    return [McpServerRead(**row) for row in rows]


@mcp_router.get("/{server_id}", response_model=McpServerRead)
def get_server(
    server_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> McpServerRead:
    return McpServerRead(**service._read_server(
        service.get_server(db, server_id, user.id)))


@mcp_router.patch("/{server_id}", response_model=McpServerRead)
def patch_server(
    server_id: uuid.UUID, data: McpServerPatch,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.mutation("mcp:update")),
) -> McpServerRead:
    return McpServerRead(**service.patch_server(db, server_id, data, user.id))


@mcp_router.delete("/{server_id}", status_code=204)
def delete_server(
    server_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("mcp:delete")),
) -> None:
    service.delete_server(db, server_id, user.id)


@mcp_router.post("/{server_id}/discover",
                 response_model=list[DiscoveredToolRead])
def discover_server(
    server_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("mcp:discover")),
) -> list[DiscoveredToolRead]:
    return [DiscoveredToolRead(**row)
            for row in service.discover_server(db, server_id, user.id)]
