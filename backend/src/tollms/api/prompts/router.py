"""Prompt library endpoints. No business logic; no services.* engine imports."""

import uuid

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from tollms.api.prompts import service
from tollms.api.prompts.schemas import (
    ArchiveVersionIn,
    AssociationIn,
    AssociationRead,
    CompareIn,
    PublishIn,
    RenderIn,
    SlotRenderIn,
    TemplateIn,
    TemplatePatch,
    TemplateRead,
    TestIn,
    TestOut,
    CompareOut,
    RenderOut,
    VersionIn,
    VersionRead,
)
from tollms.core.deps import get_db
from tollms.core.security import require_active_user
from tollms.models.user import User

router = APIRouter(prefix="/api/v1/prompts", tags=["prompts"])


@router.post("", response_model=TemplateRead, status_code=201)
def create_template(
    data: TemplateIn, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> TemplateRead:
    return TemplateRead(**service.create_template(db, data, user.id))


@router.get("", response_model=list[TemplateRead])
def list_templates(
    response: Response, owner_org_id: uuid.UUID | None = None,
    archived: bool | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = None, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> list[TemplateRead]:
    rows, next_cursor = service.list_templates(
        db, user.id, owner_org_id=owner_org_id,
        archived=archived, limit=limit, cursor=cursor)
    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor
    return [TemplateRead(**row) for row in rows]


@router.post("/associations", response_model=AssociationRead, status_code=201)
def bind_association(
    data: AssociationIn, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> AssociationRead:
    return AssociationRead(**service.bind_agent_slot(
        db, prompt_version_id=data.prompt_version_id,
        agent_version_id=data.agent_version_id, slot=data.slot,
        user_id=user.id))


@router.get("/associations", response_model=AssociationRead)
def resolve_association(
    agent_version_id: uuid.UUID, slot: str = "default",
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> AssociationRead:
    return AssociationRead(**service.resolve_agent_slot(
        db, agent_version_id, slot, user.id))


@router.post("/agent-slots/render", response_model=RenderOut)
def render_agent_slot(
    data: SlotRenderIn, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> RenderOut:
    return RenderOut(**service.render_agent_slot(
        db, data.agent_version_id, data.slot, data.variables, user.id))


@router.get("/{template_id}", response_model=TemplateRead)
def get_template(
    template_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> TemplateRead:
    return TemplateRead(**service.read_template(
        db, service.get_template(db, template_id, user.id)))


@router.patch("/{template_id}", response_model=TemplateRead)
def patch_template(
    template_id: uuid.UUID, data: TemplatePatch,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> TemplateRead:
    return TemplateRead(**service.patch_template(db, template_id, data, user.id))


@router.delete("/{template_id}", status_code=204)
def delete_template(
    template_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> None:
    service.delete_template(db, template_id, user.id)


@router.post("/{template_id}/versions", response_model=VersionRead, status_code=201)
def create_version(
    template_id: uuid.UUID, data: VersionIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> VersionRead:
    return VersionRead(**service.create_version(db, template_id, data, user.id))


@router.get("/{template_id}/versions", response_model=list[VersionRead])
def list_versions(
    template_id: uuid.UUID, response: Response,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = None, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> list[VersionRead]:
    rows, next_cursor = service.list_versions(
        db, template_id, user.id, limit=limit, cursor=cursor)
    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor
    return [VersionRead(**row) for row in rows]


@router.get("/{template_id}/versions/{version_no}", response_model=VersionRead)
def get_version(
    template_id: uuid.UUID, version_no: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> VersionRead:
    template = service.get_template(db, template_id, user.id)
    return VersionRead(**service.read_version(
        service.get_version_by_no(db, template, version_no)))


@router.post("/{template_id}/publish", response_model=TemplateRead)
def publish_version(
    template_id: uuid.UUID, data: PublishIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> TemplateRead:
    return TemplateRead(**service.publish_version(db, template_id, data, user.id))


@router.post("/{template_id}/rollback", response_model=TemplateRead)
def rollback_version(
    template_id: uuid.UUID, data: PublishIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> TemplateRead:
    return TemplateRead(**service.rollback_version(db, template_id, data, user.id))


@router.post("/{template_id}/archive", response_model=VersionRead)
def archive_version(
    template_id: uuid.UUID, data: ArchiveVersionIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> VersionRead:
    return VersionRead(**service.archive_version(db, template_id, data, user.id))


@router.post("/{template_id}/render", response_model=RenderOut)
def render_prompt(
    template_id: uuid.UUID, data: RenderIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> RenderOut:
    return RenderOut(**service.render_prompt(db, template_id, user.id, data))


@router.post("/{template_id}/test", response_model=TestOut)
async def test_prompt(
    template_id: uuid.UUID, data: TestIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> TestOut:
    return TestOut(**await service.run_prompt_test(db, template_id, user.id, data))


@router.post("/{template_id}/compare", response_model=CompareOut)
async def compare_prompt(
    template_id: uuid.UUID, data: CompareIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> CompareOut:
    result = await service.run_prompt_compare(
        db, template_id, user.id, data.a_version_no, data.b_version_no,
        data.variables, data.model_id)
    return CompareOut(**result)
