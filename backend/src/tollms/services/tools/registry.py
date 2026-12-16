"""Tool abstraction (V2 Phase 5, 5.5): definitions, validation, invocation.

``Tool`` rows are the uniform abstraction over HTTP endpoints and MCP
servers (ADR-11); agents never touch MCP directly. Invocation validates
args against the row's JSON schema, resolves credential material in memory
only, enforces the egress guard, runs pre/post guardrail hooks, executes
under the row's ``timeout_s``, and appends a ``tool_invocations`` audit row
carrying ``args_hash`` — never args, never secret material.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx
from sqlalchemy.orm import Session

from tollms.core.exceptions import ForbiddenError, NotFoundError, ValidationError
from tollms.models.organization import Membership, MembershipState
from tollms.models.tools import TOOL_RISKS, Tool, ToolCredential, ToolInvocation
from tollms.services.tools import security as security_engine

logger = logging.getLogger(__name__)

OUTPUT_ERROR_CODES = ("validation_error", "egress_blocked", "guardrail_blocked",
                      "approval_required", "tool_timeout", "transport_error",
                      "output_rejected", "tool_error")


@dataclass(frozen=True)
class TransportRequest:
    """One outbound call. Headers may carry resolved secret material —
    transports must never log or persist it."""

    url: str
    payload: dict
    headers: dict = field(default_factory=dict)
    timeout_s: float = 30.0


@dataclass(frozen=True)
class TransportResponse:
    status: int
    body: Any
    headers: dict = field(default_factory=dict)


Transport = Callable[[TransportRequest], TransportResponse]


@dataclass
class InvocationResult:
    status: str  # succeeded | failed | parked
    output: str | None = None
    approval_id: uuid.UUID | None = None
    latency_ms: int | None = None
    error_code: str | None = None


# --- JSON-schema validation (stdlib subset; no new dependency) --------------

_SIMPLE_TYPES = {
    "string": str, "integer": int, "number": (int, float),
    "boolean": bool, "object": dict, "array": list, "null": type(None),
}


def _check_type(value: Any, type_name: str, path: str) -> None:
    """JSON-schema primitive check. Bools are rejected for integer/number
    (``bool`` subclasses ``int`` in Python but is never a JSON number)."""
    expected = _SIMPLE_TYPES.get(type_name)
    if expected is None:
        raise ValidationError(f"unsupported schema type '{type_name}' at {path}")
    if type_name == "integer" and isinstance(value, bool):
        raise ValidationError(f"{path}: expected integer")
    if not isinstance(value, expected):
        raise ValidationError(f"{path}: expected {type_name}")
    if type_name == "number" and isinstance(value, bool):
        raise ValidationError(f"{path}: expected number")


def validate_args(schema: dict | None, args: Any, *, path: str = "args") -> dict:
    """Validate args against the tool's JSON schema. Returns args unchanged."""
    if not isinstance(args, dict):
        raise ValidationError(f"{path}: expected object")
    schema = schema or {}
    if not isinstance(schema, dict):
        raise ValidationError(f"{path}: tool schema is not an object")
    type_name = schema.get("type", "object")
    _check_type(args, type_name, path)
    for name in schema.get("required") or []:
        if name not in args:
            raise ValidationError(f"{path}.{name}: required")
    properties = schema.get("properties") or {}
    for name, value in args.items():
        subschema = properties.get(name)
        if subschema is None:
            if schema.get("additionalProperties") is False:
                raise ValidationError(f"{path}.{name}: unexpected property")
            continue
        _validate_value(value, subschema, f"{path}.{name}")
    return args


def _validate_value(value: Any, schema: Any, path: str) -> None:
    if not isinstance(schema, dict):
        return
    if "enum" in schema and value not in schema["enum"]:
        raise ValidationError(f"{path}: not one of {schema['enum']}")
    if "const" in schema and value != schema["const"]:
        raise ValidationError(f"{path}: unexpected value")
    type_name = schema.get("type")
    if type_name is not None:
        _check_type(value, type_name, path)
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            raise ValidationError(f"{path}: too short")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            raise ValidationError(f"{path}: too long")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            raise ValidationError(f"{path}: below minimum")
        if "maximum" in schema and value > schema["maximum"]:
            raise ValidationError(f"{path}: above maximum")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            raise ValidationError(f"{path}: too few items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            raise ValidationError(f"{path}: too many items")
        items = schema.get("items")
        if isinstance(items, dict):
            for i, item in enumerate(value):
                _validate_value(item, items, f"{path}[{i}]")
    if isinstance(value, dict):
        validate_args(schema, value, path=path)


def args_hash(args: dict) -> str:
    """Canonical sha256 over args. The audit stores this, never args."""
    canonical = json.dumps(args, sort_keys=True, separators=(",", ":"),
                           default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


# --- loading / permissions ----------------------------------------------------

def _org_member(db: Session, org_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    return db.query(Membership.id).filter(
        Membership.org_id == org_id, Membership.user_id == user_id,
        Membership.is_deleted.is_(False), Membership.state == MembershipState.ACTIVE.value,
    ).first() is not None


def load_tool(db: Session, tool_id: uuid.UUID,
              invoked_by: uuid.UUID) -> Tool:
    """Live tool in the invoker's scope, else 404-oracle."""
    tool = db.get(Tool, tool_id)
    if tool is None or tool.is_deleted:
        raise NotFoundError("tool not found")
    if tool.owner_user_id is not None:
        if tool.owner_user_id != invoked_by:
            raise NotFoundError("tool not found")
    elif tool.owner_org_id is not None:
        if not _org_member(db, tool.owner_org_id, invoked_by):
            raise NotFoundError("tool not found")
    else:  # pragma: no cover - CHECK constraint forbids this
        raise NotFoundError("tool not found")
    return tool


def requires_approval(tool: Tool | dict) -> bool:
    """High-risk tools always park; others park only when flagged."""
    risk = tool["risk"] if isinstance(tool, dict) else tool.risk
    flagged = (tool["approval_required"] if isinstance(tool, dict)
               else tool.approval_required)
    return bool(flagged) or risk == "high"


# --- audit ---------------------------------------------------------------------

def _audit(db: Session, *, tool_id: uuid.UUID, invoked_by: uuid.UUID,
           digest: str, status: str, latency_ms: int | None,
           error_code: str | None) -> None:
    """Append the invocation audit row and commit it on its own; failures
    roll back and log (audit must never mask the invocation outcome)."""
    db.add(ToolInvocation(tool_id=tool_id, invoked_by=invoked_by,
                          args_hash=digest, status=status,
                          latency_ms=latency_ms, error_code=error_code))
    try:
        db.commit()
    except Exception:
        db.rollback()
        logger.warning("tools: invocation audit write failed", exc_info=True)


# --- transports ------------------------------------------------------------------

def default_http_transport(request: TransportRequest,
                           allowlist: list[str] | None = None) -> TransportResponse:
    """httpx POST with manual redirect containment (every hop re-validated)."""
    security_engine.assert_url_allowed(request.url, allowlist=allowlist)

    def _fetch(url: str) -> tuple[int, dict, Any]:
        try:
            response = httpx.post(url, json=request.payload,
                                  headers=request.headers,
                                  timeout=request.timeout_s,
                                  follow_redirects=False)
        except httpx.TimeoutException as exc:
            raise TimeoutError(f"tool timed out: {exc}") from exc
        except httpx.HTTPError as exc:
            raise ConnectionError(f"tool transport failed: {exc}") from exc
        try:
            body: Any = response.json()
        except ValueError:
            body = response.text
        return response.status_code, dict(response.headers), body

    body, _ = security_engine.walk_redirects(
        request.url, fetch=_fetch, allowlist=allowlist)
    if isinstance(body, dict):
        status = int(body.get("status", 200)) if "status" in body else 200
    else:
        status = 200
    return TransportResponse(status=status, body=body)


def _credential_for(db: Session, tool: Tool, *,
                    invoked_by: uuid.UUID) -> str | None:
    """Resolve the tool's bound secret material in memory (audited), or
    None when the tool has no credential row. The secret must live in the
    tool's own owner scope; material is never logged or persisted here."""
    credential = db.query(ToolCredential).filter(
        ToolCredential.tool_id == tool.id).first()
    if credential is None:
        return None
    from tollms.services.secrets import resolution as secrets_engine

    secret = db.get(secrets_engine.Secret, credential.secret_id)
    if secret is None or secret.is_deleted:
        raise NotFoundError("secret not found")
    secrets_engine.assert_secret_scope(
        secret, owner_user_id=tool.owner_user_id,
        owner_org_id=tool.owner_org_id)
    return secrets_engine.resolve_secret_material(
        db, secret_id=credential.secret_id, actor_user_id=invoked_by,
        purpose={"action": "tool_call", "tool_id": str(tool.id)})


# --- invocation --------------------------------------------------------------------

def invoke(db: Session, tool_id: uuid.UUID, args: dict, *,
           invoked_by: uuid.UUID, org_id: uuid.UUID | None = None,
           endpoint: str | None = None,
           transport: Transport | None = None,
           allowlist: list[str] | None = None,
           auth_scheme: str = "bearer",
           pre_approved: bool = False,
           run_id: uuid.UUID | None = None,
           step_id: uuid.UUID | None = None,
           agent_version_id: uuid.UUID | None = None) -> InvocationResult:
    """Validate → approve-gate → resolve secret → guard → execute → audit.

    ``transport`` overrides the outbound call (tests inject fakes; production
    uses httpx/MCP). Approval-required tools park unless ``pre_approved``
    (the executor parks first and resumes through the seam).
    """
    tool = load_tool(db, tool_id, invoked_by)
    digest = args_hash(args if isinstance(args, dict) else {})
    try:
        validate_args(tool.schema_ if isinstance(tool.schema_, dict) else {},
                      args)
    except ValidationError:
        _audit(db, tool_id=tool.id, invoked_by=invoked_by, digest=digest,
               status="failed", latency_ms=0, error_code="validation_error")
        raise
    if requires_approval(tool) and not pre_approved:
        if run_id is None or step_id is None:
            raise ValidationError(
                "tool requires human approval: invoke it from an agent run")
        from tollms.services.tools import approvals as approvals_engine

        approval = approvals_engine.request_for_tool(
            db, run_id=run_id, step_id=step_id, requested_by=invoked_by,
            tool_name=tool.name)
        return InvocationResult(status="parked",
                                approval_id=approval["id"],
                                error_code="approval_required")
    started = time.monotonic()
    try:
        if tool.kind == "http":
            effective_endpoint = endpoint or tool.endpoint
            if not effective_endpoint:
                raise ValidationError("http tools require an endpoint")
            security_engine.assert_url_allowed(
                effective_endpoint, allowlist=allowlist)
            credential = _credential_for(db, tool, invoked_by=invoked_by)
            headers = ({"Authorization": f"Bearer {credential}"}
                       if credential and auth_scheme == "bearer" else {})
            request = TransportRequest(url=effective_endpoint, payload=args,
                                       headers=headers,
                                       timeout_s=float(tool.timeout_s))
            if transport is not None:
                call = transport
            else:
                captured_allowlist = allowlist

                def call(request: TransportRequest) -> TransportResponse:
                    return default_http_transport(
                        request, allowlist=captured_allowlist)
        elif tool.kind == "mcp":
            from tollms.services.tools import mcp as mcp_engine

            call, request = mcp_engine.prepare_call(
                db, tool, args, invoked_by=invoked_by, allowlist=allowlist,
                transport=transport)
        else:  # pragma: no cover - CHECK constraint forbids this
            raise ValidationError(f"unknown tool kind: {tool.kind}")
        security_engine.pre_tool_guardrails(
            db, user_id=invoked_by, org_id=org_id or tool.owner_org_id,
            text=json.dumps(args, default=str),
            agent_version_id=agent_version_id)
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(call, request)
            try:
                response = future.result(timeout=float(tool.timeout_s))
            except concurrent.futures.TimeoutError as exc:
                raise TimeoutError(
                    f"tool timed out after {tool.timeout_s}s") from exc
        if response.status >= 400:
            raise ConnectionError(f"tool returned status {response.status}")
        output = security_engine.sanitize_output(
            response.body.get("output", response.body)
            if isinstance(response.body, dict) else response.body)
        security_engine.post_tool_guardrails(
            db, user_id=invoked_by, org_id=org_id or tool.owner_org_id,
            text=output, agent_version_id=agent_version_id)
    except ForbiddenError as exc:
        code = ("egress_blocked" if "egress_blocked" in str(exc)
                else "guardrail_blocked")
        latency = int((time.monotonic() - started) * 1000)
        _audit(db, tool_id=tool.id, invoked_by=invoked_by, digest=digest,
               status="failed", latency_ms=latency, error_code=code)
        raise
    except (TimeoutError, concurrent.futures.TimeoutError) as exc:
        latency = int((time.monotonic() - started) * 1000)
        _audit(db, tool_id=tool.id, invoked_by=invoked_by, digest=digest,
               status="failed", latency_ms=latency, error_code="tool_timeout")
        from tollms.core.exceptions import ProviderTimeoutError

        raise ProviderTimeoutError(str(exc)) from exc
    except (ValidationError, NotFoundError):
        raise
    except Exception as exc:
        latency = int((time.monotonic() - started) * 1000)
        _audit(db, tool_id=tool.id, invoked_by=invoked_by, digest=digest,
               status="failed", latency_ms=latency,
               error_code="transport_error")
        from tollms.core.exceptions import ProviderError

        raise ProviderError(f"tool transport failed: {exc}") from exc
    latency = int((time.monotonic() - started) * 1000)
    _audit(db, tool_id=tool.id, invoked_by=invoked_by, digest=digest,
           status="succeeded", latency_ms=latency, error_code=None)
    return InvocationResult(status="succeeded", output=output,
                            latency_ms=latency)


def build_executor_tool_call(db: Session, invoked_by: uuid.UUID,
                             *, org_id: uuid.UUID | None = None,
                             endpoint_for: Callable[[uuid.UUID], str | None] | None = None,
                             transport: Transport | None = None,
                             agent_version_id: uuid.UUID | None = None,
                             ) -> Callable[[uuid.UUID, dict], dict]:
    """``tool_call`` seam for ``services.agents.executor.run_loop``.

    The executor parks approval-required calls itself, so the seam invokes
    pre-approved. Resolves ``endpoint_for`` when supplied, else the stored
    ``tools.endpoint`` inside ``invoke``. Returns ``{"output": ...}``; any
    failure raises and the executor records a failed step (never leaks args
    or material).
    """

    def _call(tool_id: uuid.UUID, args: dict) -> dict:
        endpoint = endpoint_for(tool_id) if endpoint_for is not None else None
        result = invoke(
            db, tool_id, args, invoked_by=invoked_by, org_id=org_id,
            endpoint=endpoint, transport=transport, pre_approved=True,
            agent_version_id=agent_version_id)
        if result.status != "succeeded":
            raise ValidationError(
                f"tool did not succeed: {result.error_code}")
        return {"output": result.output or ""}

    return _call


def tool_definition(tool: Tool) -> dict:
    """Public definition view: schema + policy, never secret material."""
    credential_hint = tool.credential is not None
    return {
        "id": tool.id, "name": tool.name, "kind": tool.kind,
        "schema": tool.schema_, "timeout_s": tool.timeout_s,
        "max_concurrency": tool.max_concurrency, "risk": tool.risk,
        "approval_required": tool.approval_required,
        "has_credential": credential_hint,
        "endpoint": tool.endpoint,
        "mcp_server_id": tool.mcp_server_id,
    }


__all__ = [
    "TOOL_RISKS", "InvocationResult", "Transport", "TransportRequest",
    "TransportResponse", "args_hash", "build_executor_tool_call", "invoke",
    "load_tool", "requires_approval", "tool_definition", "validate_args",
]
