"""Platform-admin embd service management. Thin: no business logic."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from tollms.api.embedding_service import service
from tollms.api.embedding_service.schemas import (
    BenchmarkIn,
    BenchmarkRead,
    DownloadIn,
    DownloadRead,
    DownloadsRead,
    ServiceConfigIn,
    ServicePlanRead,
    ServiceStatusRead,
    SwitchIn,
    SwitchRead,
)
from tollms.core.deps import get_db
from tollms.core.security import platform_admin_required

router = APIRouter(prefix="/api/v1/embedding-service",
                   tags=["embedding-service"])


@router.get("/status", response_model=ServiceStatusRead)
async def get_status(
    db: Session = Depends(get_db),
    _admin=Depends(platform_admin_required),
) -> ServiceStatusRead:
    return ServiceStatusRead(**await service.get_status(db))


@router.put("/config", response_model=ServicePlanRead)
async def plan_config(
    data: ServiceConfigIn,
    db: Session = Depends(get_db),
    _admin=Depends(platform_admin_required),
) -> ServicePlanRead:
    return ServicePlanRead(**await service.plan_config(db, data))


@router.post("/switch", response_model=SwitchRead)
async def switch_model(
    data: SwitchIn,
    db: Session = Depends(get_db),
    _admin=Depends(platform_admin_required),
) -> SwitchRead:
    return SwitchRead(**await service.switch_model(db, data))


@router.post("/download", response_model=DownloadRead)
async def download_model(
    data: DownloadIn,
    db: Session = Depends(get_db),
    _admin=Depends(platform_admin_required),
) -> DownloadRead:
    return DownloadRead(**await service.download_model(db, data))


@router.get("/models", response_model=list[dict])
async def list_catalog_models(
    db: Session = Depends(get_db),
    _admin=Depends(platform_admin_required),
) -> list[dict]:
    """embd catalog proxy: [{model_id, revision, dims, downloaded,
    capabilities}] for the frontend contract (platform-admin only)."""
    return await service.list_catalog_models(db)


@router.get("/downloads", response_model=DownloadsRead)
async def list_downloads(
    db: Session = Depends(get_db),
    _admin=Depends(platform_admin_required),
) -> DownloadsRead:
    return DownloadsRead(**await service.list_downloads(db))


@router.post("/benchmark", response_model=BenchmarkRead)
async def run_benchmark(
    data: BenchmarkIn,
    db: Session = Depends(get_db),
    _admin=Depends(platform_admin_required),
) -> BenchmarkRead:
    return BenchmarkRead(**await service.run_benchmark(db, data))
