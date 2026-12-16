"""Eval endpoints only. No business logic."""

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from tollms.api.evals import service
from tollms.api import rate_limits
from tollms.api.evals.schemas import (
    ComparisonRead,
    DatasetCreate,
    DatasetList,
    DatasetRead,
    EvalItemBulkCreate,
    EvalItemCreate,
    EvalItemList,
    EvalItemRead,
    FailureAnalysisRead,
    ResultList,
    RunCreate,
    RunList,
    RunQueued,
    RunRead,
)
from tollms.core.deps import get_db
from tollms.core.security import require_active_user
from tollms.models.user import User

router = APIRouter(prefix="/api/v1/evals", tags=["evals"])


def _dataset(row: dict) -> DatasetRead:
    return DatasetRead(id=row["id"], name=row["name"],
                       owner_user_id=row.get("owner_user_id"),
                       owner_org_id=row.get("owner_org_id"),
                       item_count=row.get("item_count", 0),
                       created_at=row.get("created_at"),
                       updated_at=row.get("updated_at"))


def _item(row: dict) -> EvalItemRead:
    return EvalItemRead(id=row["id"], dataset_id=row["dataset_id"],
                        input_ref=row["input_ref"],
                        expected=dict(row.get("expected") or {}),
                        created_at=row.get("created_at"))


def _run(row: dict) -> RunRead:
    return RunRead(id=row["id"], dataset_id=row["dataset_id"],
                   target_type=row["target_type"], target_id=row["target_id"],
                   model_id=row.get("model_id"),
                   status=row["status"], aggregate=row.get("aggregate"),
                   created_at=row.get("created_at"),
                   updated_at=row.get("updated_at"),
                   finished_at=row.get("finished_at"))


@router.post("/datasets", response_model=DatasetRead, status_code=201)
def create_dataset(
    data: DatasetCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.mutation("evals:dataset-create")),
) -> DatasetRead:
    return _dataset(service.create_dataset(db, user.id, data))


@router.get("/datasets", response_model=DatasetList)
def list_datasets(
    org_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> DatasetList:
    return DatasetList(items=[
        _dataset(r) for r in service.list_datasets(
            db, user.id, org_id=org_id, limit=limit)])


@router.get("/datasets/{dataset_id}", response_model=DatasetRead)
def get_dataset(
    dataset_id: uuid.UUID,
    org_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> DatasetRead:
    return _dataset(service.get_dataset(db, user.id, dataset_id,
                                       org_id=org_id))


@router.post("/datasets/{dataset_id}/items", response_model=EvalItemList,
             status_code=201)
def add_items(
    dataset_id: uuid.UUID,
    data: EvalItemCreate | EvalItemBulkCreate,
    org_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.mutation("evals:items-add")),
) -> EvalItemList:
    items = data.items if isinstance(data, EvalItemBulkCreate) else [data]
    return EvalItemList(items=[
        _item(r) for r in service.add_items(
            db, user.id, dataset_id, items, org_id=org_id)])


@router.get("/datasets/{dataset_id}/items", response_model=EvalItemList)
def list_items(
    dataset_id: uuid.UUID,
    org_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> EvalItemList:
    return EvalItemList(items=[
        _item(r) for r in service.list_items(
            db, user.id, dataset_id, org_id=org_id)])


@router.post("/datasets/{dataset_id}/runs", response_model=RunQueued,
             status_code=202)
def start_run(
    dataset_id: uuid.UUID,
    data: RunCreate,
    org_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("evals:run-start")),
) -> RunQueued:
    row = service.start_run(db, user.id, dataset_id, data, org_id=org_id)
    return RunQueued(run_id=row["id"], status=row["status"])


@router.get("/datasets/{dataset_id}/runs", response_model=RunList)
def list_runs(
    dataset_id: uuid.UUID,
    org_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> RunList:
    return RunList(items=[
        _run(r) for r in service.list_runs(
            db, user.id, dataset_id, org_id=org_id, limit=limit)])


@router.get("/runs/compare", response_model=ComparisonRead)
def compare_runs(
    base_id: uuid.UUID,
    candidate_id: uuid.UUID,
    org_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> ComparisonRead:
    return ComparisonRead(**service.compare_runs(
        db, user.id, base_id, candidate_id, org_id=org_id))


@router.get("/runs/{run_id}", response_model=RunRead)
def get_run(
    run_id: uuid.UUID,
    org_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> RunRead:
    return _run(service.get_run(db, user.id, run_id, org_id=org_id))


@router.get("/runs/{run_id}/results", response_model=ResultList)
def get_results(
    run_id: uuid.UUID,
    org_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> ResultList:
    return ResultList(**service.get_results(db, user.id, run_id,
                                            org_id=org_id))




@router.get("/runs/{run_id}/failures", response_model=FailureAnalysisRead)
def analyze_failures(
    run_id: uuid.UUID,
    org_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> FailureAnalysisRead:
    return FailureAnalysisRead(**service.analyze_failures(
        db, user.id, run_id, org_id=org_id))
