from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.api.deps import get_current_user
from app.contracts.model_registry import serving_environment
from app.core.config import settings
from app.schemas.model_catalog import ModelCatalog, ModelCatalogEntry
from app.services.promoted_model_resolver import (
    PromotedModelResolutionError,
    PromotedModelResolver,
)

router = APIRouter(tags=["models"])
_NO_CACHE = {"Cache-Control": "no-store"}


@router.get(
    "/models",
    response_model=ModelCatalog,
    dependencies=[Depends(get_current_user)],
)
def list_models(response: Response) -> ModelCatalog:
    """List serving-environment approvals from the read-only registry."""
    try:
        resolver = PromotedModelResolver(
            Path(settings.MODEL_REGISTRY_PATH),
            repository_root=Path(settings.MODEL_ARTIFACT_ROOT),
        )
        default, candidates = resolver.list_approved_models(
            serving_environment(settings.ENVIRONMENT)
        )
    except (PromotedModelResolutionError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="model_catalog_unavailable",
            headers=_NO_CACHE,
        ) from exc

    response.headers.update(_NO_CACHE)
    return ModelCatalog(
        default_registry_version=default,
        models=[
            ModelCatalogEntry(
                registry_model_version=candidate.model_version,
                model_family=candidate.model_family,
                package_id=candidate.package_id,
                dataset_category=candidate.dataset_category,
            )
            for candidate in candidates
        ],
    )
