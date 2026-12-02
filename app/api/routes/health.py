from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.orm import Session
from pathlib import Path

from app.api.deps import get_db
from app.core.config import settings
from app.contracts.model_registry import serving_environment
from app.services.promoted_model_resolver import (
    PromotedModelResolutionError,
    PromotedModelResolver,
)

router = APIRouter(tags=["health"])


@router.get("/health")
def health_check():
    return {
        "status": "ok",
        "service": settings.PROJECT_NAME,
        "environment": settings.ENVIRONMENT,
    }


@router.get("/health/db")
def database_health_check(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "connected"}


@router.get("/health/model")
def model_health_check():
    """Expose the selected version without registry paths or private metadata."""
    try:
        resolver = PromotedModelResolver(
            Path(settings.MODEL_REGISTRY_PATH),
            repository_root=Path(settings.MODEL_ARTIFACT_ROOT),
        )
        environment = serving_environment(settings.ENVIRONMENT)
        admission = resolver.resolve_for_admission(environment)
        selection = resolver.resolve_pinned(
            admission.model_version,
            admission.package_id,
            admission.package_manifest_sha256,
        )
    except (PromotedModelResolutionError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="production_model_unavailable",
        ) from exc
    return {
        "status": "selected",
        "model_version": selection.model_version,
        "package_id": selection.package_id,
    }
