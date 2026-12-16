"""Agents + secrets endpoints. No business logic; no services.* imports."""

import uuid

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from tollms.api.agents import service
from tollms.api import rate_limits
from tollms.api.agents.schemas import (
    AccessEventRead,
    AgentIn,
    AgentPatch,
    AgentRead,
    ArchiveIn,
    GrantIn,
    GrantRead,
    PublishIn,
    RotateIn,
    RunRead,
    SecretIn,
    SecretPatch,
    SecretRead,
    StepRead,
    VersionIn,
    VersionRead,
)
from tollms.core.deps import get_db
from tollms.core.security import require_active_user
from tollms.models.user import User

router = APIRouter(prefix="/api/v1/agents", tags=["agents"])
secrets_router = APIRouter(prefix="/api/v1/secrets", tags=["secrets"])


# --- agents ---------------------------------------------------------------

@router.post("", response_model=AgentRead, status_code=201)
def create_agent(
    data: AgentIn, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.mutation("agents:create")),
) -> AgentRead:
    return AgentRead(**service.create_agent(db, data, user.id))


@router.get("", response_model=list[AgentRead])
def list_agents(
    response: Response, owner_org_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = None, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> list[AgentRead]:
    rows, next_cursor = service.list_agents(
        db, user.id, owner_org_id=owner_org_id, limit=limit, cursor=cursor)
    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor
    return [AgentRead(**row) for row in rows]


@router.get("/{agent_id}", response_model=AgentRead)
def get_agent(
    agent_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> AgentRead:
    return AgentRead(**service._read_agent(
        db, service.get_agent(db, agent_id, user.id)))


@router.patch("/{agent_id}", response_model=AgentRead)
def patch_agent(
    agent_id: uuid.UUID, data: AgentPatch,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.mutation("agents:update")),
) -> AgentRead:
    return AgentRead(**service.patch_agent(db, agent_id, data, user.id))


@router.delete("/{agent_id}", status_code=204)
def delete_agent(
    agent_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("agents:delete")),
) -> None:
    service.delete_agent(db, agent_id, user.id)


# --- versions -------------------------------------------------------------

@router.post("/{agent_id}/versions", response_model=VersionRead,
             status_code=201)
def create_version(
    agent_id: uuid.UUID, data: VersionIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.mutation("agents:version-create")),
) -> VersionRead:
    return VersionRead(**service.create_version(db, agent_id, data, user.id))


@router.get("/{agent_id}/versions", response_model=list[VersionRead])
def list_versions(
    agent_id: uuid.UUID, response: Response,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = None, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> list[VersionRead]:
    rows, next_cursor = service.list_versions(
        db, agent_id, user.id, limit=limit, cursor=cursor)
    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor
    return [VersionRead(**row) for row in rows]


@router.get("/{agent_id}/versions/{version_no}", response_model=VersionRead)
def get_version(
    agent_id: uuid.UUID, version_no: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> VersionRead:
    agent = service.get_agent(db, agent_id, user.id)
    return VersionRead(**service._read_version(
        db, service.get_version_by_no(db, agent, version_no)))


@router.post("/{agent_id}/publish", response_model=AgentRead)
def publish_version(
    agent_id: uuid.UUID, data: PublishIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("agents:publish")),
) -> AgentRead:
    return AgentRead(**service.publish_version(
        db, agent_id, data.version_no, user.id))


@router.post("/{agent_id}/rollback", response_model=AgentRead)
def rollback_version(
    agent_id: uuid.UUID, data: PublishIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("agents:publish")),
) -> AgentRead:
    return AgentRead(**service.rollback_version(
        db, agent_id, data.version_no, user.id))


@router.post("/{agent_id}/archive", response_model=VersionRead)
def archive_version(
    agent_id: uuid.UUID, data: ArchiveIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("agents:publish")),
) -> VersionRead:
    return VersionRead(**service.archive_version(
        db, agent_id, data.version_no, user.id))


# --- grants ---------------------------------------------------------------

@router.post("/{agent_id}/grants", response_model=GrantRead, status_code=201)
def create_grant(
    agent_id: uuid.UUID, data: GrantIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("agents:grant")),
) -> GrantRead:
    return GrantRead(**service.create_grant(db, agent_id, data, user.id))


@router.get("/{agent_id}/grants", response_model=list[GrantRead])
def list_grants(
    agent_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> list[GrantRead]:
    return [GrantRead(**row)
            for row in service.list_grants(db, agent_id, user.id)]


@router.delete("/{agent_id}/grants/{grant_id}", status_code=204)
def delete_grant(
    agent_id: uuid.UUID, grant_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("agents:grant")),
) -> None:
    service.delete_grant(db, agent_id, grant_id, user.id)


# --- runs / steps (inspector reads) ---------------------------------------

@router.get("/{agent_id}/runs", response_model=list[RunRead])
def list_runs(
    agent_id: uuid.UUID, response: Response,
    status: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = None, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> list[RunRead]:
    rows, next_cursor = service.list_runs(
        db, agent_id, user.id, status=status, limit=limit, cursor=cursor)
    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor
    return [RunRead(**row) for row in rows]


@router.get("/runs/{run_id}", response_model=RunRead)
def get_run(
    run_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> RunRead:
    return RunRead(**service._read_run(
        service.get_run(db, run_id, user.id)))


@router.get("/runs/{run_id}/steps", response_model=list[StepRead])
def list_steps(
    run_id: uuid.UUID, response: Response,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = None, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> list[StepRead]:
    rows, next_cursor = service.list_steps(
        db, run_id, user.id, limit=limit, cursor=cursor)
    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor
    return [StepRead(**row) for row in rows]


# --- secrets (write-only material; NEVER echoes secrets) ------------------

@secrets_router.post("", response_model=SecretRead, status_code=201)
def create_secret(
    data: SecretIn, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("secrets:create")),
) -> SecretRead:
    return SecretRead(**service.create_secret(db, data, user.id))


@secrets_router.get("", response_model=list[SecretRead])
def list_secrets(
    response: Response, owner_org_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = None, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> list[SecretRead]:
    rows, next_cursor = service.list_secrets(
        db, user.id, owner_org_id=owner_org_id, limit=limit, cursor=cursor)
    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor
    return [SecretRead(**row) for row in rows]


@secrets_router.get("/{secret_id}", response_model=SecretRead)
def get_secret(
    secret_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> SecretRead:
    return SecretRead(**service._read_secret(
        service.get_secret(db, secret_id, user.id)))


@secrets_router.patch("/{secret_id}", response_model=SecretRead)
def patch_secret(
    secret_id: uuid.UUID, data: SecretPatch,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.mutation("secrets:update")),
) -> SecretRead:
    return SecretRead(**service.patch_secret(db, secret_id, data, user.id))


@secrets_router.delete("/{secret_id}", status_code=204)
def delete_secret(
    secret_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("secrets:delete")),
) -> None:
    service.delete_secret(db, secret_id, user.id)


@secrets_router.post("/{secret_id}/rotate", response_model=SecretRead)
def rotate_secret(
    secret_id: uuid.UUID, data: RotateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("secrets:rotate")),
) -> SecretRead:
    return SecretRead(**service.rotate_secret(db, secret_id, data, user.id))


@secrets_router.get("/{secret_id}/access-events",
                     response_model=list[AccessEventRead])
def list_access_events(
    secret_id: uuid.UUID, response: Response,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = None, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> list[AccessEventRead]:
    rows, next_cursor = service.list_access_events(
        db, secret_id, user.id, limit=limit, cursor=cursor)
    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor
    return [AccessEventRead(**row) for row in rows]
