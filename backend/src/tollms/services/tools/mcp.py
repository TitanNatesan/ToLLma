"""MCP engine (V2 Phase 5, 5.6): client, discovery → registration, invocation.

No live MCP server exists in this environment, so the transport is injected:
tests use ``MockMcpTransport`` (live-server verification stays BLOCKED) and
production uses ``HttpxMcpTransport`` (streamable-http / SSE-shaped JSON-RPC
POST). Invocation always funnels through ``registry.invoke`` — agents never
touch MCP directly — and failures map to the tool error taxonomy with audit.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx
from sqlalchemy.orm import Session

from tollms.core.exceptions import ConflictError, NotFoundError, ValidationError
from tollms.models.organization import Membership, MembershipState
from tollms.models.tools import MCP_TRANSPORTS, McpServer, Tool
from tollms.services.tools import security as security_engine
from tollms.services.tools.registry import (
    TransportRequest,
    TransportResponse,
)

logger = logging.getLogger(__name__)

# No live MCP server in this environment: live-server verification stays
# BLOCKED until one is provisioned; MockMcpTransport covers the contract.
LIVE_BLOCKED = True


@dataclass
class ToolCandidate:
    name: str
    description: str | None = None
    schema: dict = field(default_factory=lambda: {"type": "object"})


class MockMcpTransport:
    """Canned JSON-RPC MCP server. ``routes`` maps method -> response/callback."""

    def __init__(self, routes: dict[str, Any] | None = None):
        self.routes = routes or {}
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, method: str, params: dict) -> dict:
        self.calls.append((method, dict(params)))
        handler = self.routes.get(method)
        if handler is None:
            raise ConnectionError(f"mock MCP: unknown method {method}")
        return handler(dict(params)) if callable(handler) else handler


McpTransport = Callable[[str, dict], dict]


class HttpxMcpTransport:
    """JSON-RPC POST client for sse / streamable-http servers (live path)."""

    def __init__(self, base_url: str, *, secret: str | None = None,
                 timeout_s: float = 30.0):
        # Single getaddrinfo round: validate + pin from the same answer set.
        # The pins are captured here and reused per call — a second resolve
        # at call time could return a different (attacker-flipped) answer set.
        pins: dict[str, list[str]] = {}
        security_engine.assert_url_allowed(base_url, _pins=pins)
        self.base_url = base_url
        self._pins = pins
        self.secret = secret
        self.timeout_s = timeout_s

    def __call__(self, method: str, params: dict) -> dict:
        # MCP streamable-HTTP requires the client to accept both JSON and
        # SSE; without it spec-compliant servers answer 406 (verified live
        # against FastMCP 1.28.1, which returns a JSON-RPC error body).
        headers = {"Accept": "application/json, text/event-stream",
                   "Content-Type": "application/json"}
        if self.secret:
            headers["Authorization"] = f"Bearer {self.secret}"
        try:
            with security_engine.pinned_dns(dict(self._pins)):
                response = httpx.post(
                    self.base_url,
                    json={"jsonrpc": "2.0", "id": uuid.uuid4().hex,
                          "method": method, "params": params},
                    headers=headers, timeout=self.timeout_s,
                    follow_redirects=False)
        except httpx.TimeoutException as exc:
            raise TimeoutError(f"mcp timed out: {exc}") from exc
        except httpx.HTTPError as exc:
            raise ConnectionError(f"mcp transport failed: {exc}") from exc
        try:
            body = response.json()
        except ValueError as exc:
            raise ConnectionError("mcp returned non-JSON") from exc
        if isinstance(body, dict) and body.get("error"):
            raise ConnectionError(f"mcp error: {body['error']}")
        result = body.get("result", body) if isinstance(body, dict) else body
        return result if isinstance(result, dict) else {"result": result}


def _server_scope_ok(db: Session, server: McpServer,
                     user_id: uuid.UUID) -> None:
    """Scope gate: personal owner, or ACTIVE member of the owning org —
    anything else is the same 404 (no cross-scope existence oracle)."""
    if server.owner_user_id is not None:
        if server.owner_user_id != user_id:
            raise NotFoundError("mcp server not found")
        return
    if server.owner_org_id is not None:
        hit = db.query(Membership.id).filter(
            Membership.org_id == server.owner_org_id,
            Membership.user_id == user_id,
            Membership.is_deleted.is_(False),
            Membership.state == MembershipState.ACTIVE.value).first()
        if hit is not None:
            return
    raise NotFoundError("mcp server not found")


def load_server(db: Session, server_id: uuid.UUID,
                user_id: uuid.UUID) -> McpServer:
    """Live server in the caller's scope, else 404-oracle."""
    server = db.get(McpServer, server_id)
    if server is None or server.is_deleted:
        raise NotFoundError("mcp server not found")
    _server_scope_ok(db, server, user_id)
    return server


def discover(transport: McpTransport) -> list[ToolCandidate]:
    """List tools on the MCP server → normalized candidates.

    Raises ConnectionError (→ transport_error audit) when the server
    misbehaves.
    """
    try:
        result = transport("tools/list", {})
    except (TimeoutError, ConnectionError):
        raise
    except Exception as exc:
        raise ConnectionError(f"mcp discovery failed: {exc}") from exc
    raw = result.get("tools", []) if isinstance(result, dict) else []
    candidates = []
    for entry in raw:
        if not isinstance(entry, dict) or not entry.get("name"):
            logger.warning("mcp: skipping unnamed tool entry")
            continue
        schema = entry.get("inputSchema") or entry.get("schema") or {}
        candidates.append(ToolCandidate(
            name=str(entry["name"]), description=entry.get("description"),
            schema=schema if isinstance(schema, dict) else {}))
    return candidates


def register_discovered(db: Session, *, server: McpServer,
                        candidates: list[ToolCandidate]) -> list[Tool]:
    """Discovery → registration: one ``kind='mcp'`` tool row per candidate.

    Same-name live rows are reused (idempotent re-discovery), never
    duplicated. Secret material is never involved — servers hold only a
    ``secret_id`` pointer.
    """
    if server.transport not in MCP_TRANSPORTS:
        raise ValidationError(f"unknown mcp transport: {server.transport}")
    tools = []
    for candidate in candidates:
        existing = db.query(Tool).filter(
            Tool.mcp_server_id == server.id, Tool.name == candidate.name,
            Tool.is_deleted.is_(False)).first()
        if existing is not None:
            tools.append(existing)
            continue
        tool = Tool(owner_user_id=server.owner_user_id,
                    owner_org_id=server.owner_org_id, kind="mcp",
                    name=candidate.name, mcp_server_id=server.id,
                    schema_=candidate.schema or {"type": "object"})
        db.add(tool)
        try:
            db.commit()
        except Exception as exc:
            db.rollback()
            raise ConflictError(
                f"tool '{candidate.name}' already exists") from exc
        db.refresh(tool)
        tools.append(tool)
        logger.info("mcp: registered tool %s from server %s",
                    candidate.name, server.id)
    return tools


def prepare_call(db: Session, tool: Tool, args: dict, *,
                 invoked_by: uuid.UUID,
                 allowlist: list[str] | None = None,
                 transport: McpTransport | Any = None,
                 ) -> tuple[Any, TransportRequest]:
    """Build the registry transport call for an MCP tool.

    Resolves the server row + its secret in memory (audited), validates the
    server URL through the egress guard, and adapts the MCP transport to the
    registry ``Transport`` signature.
    """
    if tool.mcp_server_id is None:
        raise ValidationError("mcp tool has no server")
    server = db.get(McpServer, tool.mcp_server_id)
    if server is None or server.is_deleted:
        raise NotFoundError("mcp server not found")
    _server_scope_ok(db, server, invoked_by)
    security_engine.assert_url_allowed(server.base_url, allowlist=allowlist)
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
            db, secret_id=server.secret_id, actor_user_id=invoked_by,
            purpose={"action": "mcp_invoke", "tool_id": str(tool.id),
                     "mcp_server_id": str(server.id)})
    mcp_transport: McpTransport = transport if transport is not None \
        else HttpxMcpTransport(server.base_url, secret=secret,
                               timeout_s=float(server.timeout_s))

    def _call(request: TransportRequest) -> TransportResponse:
        try:
            result = mcp_transport("tools/call", {
                "name": tool.name, "arguments": request.payload})
        except (TimeoutError, ConnectionError):
            raise
        except Exception as exc:
            raise ConnectionError(f"mcp call failed: {exc}") from exc
        # MCP signals tool failure inside result.isError (HTTP stays 200);
        # without this check failed tools would audit as succeeded.
        if isinstance(result, dict) and result.get("isError"):
            detail = ""
            content = result.get("content")
            if isinstance(content, list) and content:
                first = content[0]
                if isinstance(first, dict) and isinstance(
                        first.get("text"), str):
                    detail = f": {first['text'][:200]}"
            raise ConnectionError(f"mcp tool error{detail}")
        return TransportResponse(status=200, body=result)

    return _call, TransportRequest(
        url=server.base_url, payload=args,
        timeout_s=float(tool.timeout_s))
