"""Image-level inference using one already-loaded production package."""

from __future__ import annotations

import time
from collections import OrderedDict
from pathlib import Path
from threading import Lock

import torch

from app.contracts.inference import (
    ONLINE_INPUT_CONTRACT,
    AnomalyInferenceResult,
    classify_anomaly_score,
)
from app.services.image_preprocessing_service import (
    ImagePreprocessingService,
    image_preprocessing_service,
)
from app.services.metrics_service import log_metrics_failure
from app.services.model_package_loader import (
    ModelPackageCompatibilityError,
    ModelPackageError,
    ProductionModelPackage,
    load_promoted_model_package,
    resolve_production_model_selection,
)
from app.services.promoted_model_resolver import (
    PinnedModelSelection,
    PromotedModelSelection,
)
from app.services.quality_monitor import quality_observer


class AnomalyInferenceService:
    """Score images without reloading or mutating the frozen package."""

    def __init__(
        self,
        *,
        package: ProductionModelPackage,
        preprocessing_service: ImagePreprocessingService = (
            image_preprocessing_service
        ),
    ) -> None:
        _, contract_height, contract_width = ONLINE_INPUT_CONTRACT.storage_tensor_shape
        if (
            preprocessing_service.target_width != contract_width
            or preprocessing_service.target_height != contract_height
        ):
            raise ModelPackageCompatibilityError(
                "Preprocessing dimensions do not match the production contract."
            )
        self.package = package
        self.preprocessing_service = preprocessing_service

    def predict(self, image: bytes | str | Path) -> AnomalyInferenceResult:
        started_at = time.perf_counter()
        if isinstance(image, bytes):
            preprocessed = self.preprocessing_service.preprocess_bytes(image)
        else:
            preprocessed = self.preprocessing_service.preprocess(image)
        images = torch.from_numpy(preprocessed.array).unsqueeze(0)

        features = self.package.feature_extractor.extract(images)
        scores = self.package.scorer.score(features.detach().to("cpu").numpy())
        if scores.shape != (1,):
            raise ModelPackageError("Inference must produce exactly one anomaly score.")

        score = float(scores[0])
        predicted_label = classify_anomaly_score(
            score=score,
            threshold=self.package.threshold,
        )
        latency_ms = max(0, round((time.perf_counter() - started_at) * 1000))

        result = AnomalyInferenceResult(
            predicted_label=predicted_label,
            anomaly_score=score,
            threshold=self.package.threshold,
            model_version=self.package.package_id,
            model_lineage=self.package.lineage,
            latency_ms=latency_ms,
        )
        observe = quality_observer.get()
        if observe is not None:
            try:
                observe(preprocessed, result)
            except Exception:
                log_metrics_failure("worker")
        return result


_inference_cache: OrderedDict[tuple[str, str, str], object] = OrderedDict()
_inference_cache_lock = Lock()


def _clear_inference_cache() -> None:
    with _inference_cache_lock:
        _inference_cache.clear()


def _cache_service(key: tuple[str, str, str], factory):
    with _inference_cache_lock:
        service = _inference_cache.get(key)
        if service is not None:
            _inference_cache.move_to_end(key)
            return service
        # Do not evict a usable entry until the new package fully validates.
        service = factory()
        if len(_inference_cache) == 2:
            _inference_cache.popitem(last=False)
        _inference_cache[key] = service
        return service


def _get_anomaly_inference_service_for_selection(
    selection: PromotedModelSelection,
) -> AnomalyInferenceService:
    key = (
        selection.model_version,
        selection.package_id,
        selection.package_manifest_sha256,
    )
    return _cache_service(
        key,
        lambda: AnomalyInferenceService(package=load_promoted_model_package(selection)),
    )


def get_pinned_inference_service(
    selection: PinnedModelSelection, *, repository_root: Path
):
    key = (
        selection.model_version,
        selection.package_id,
        selection.package_manifest_sha256,
    )

    def load():
        if selection.candidate.model_family == "resnet18_knn":
            baseline = PromotedModelSelection.from_candidate(
                selection.candidate, repository_root=repository_root
            )
            return AnomalyInferenceService(
                package=load_promoted_model_package(baseline)
            )
        if selection.candidate.model_family == "patchcore":
            from app.services.patchcore_inference_service import (
                PatchCoreInferenceService,
            )

            return PatchCoreInferenceService(selection, repository_root=repository_root)
        raise ModelPackageCompatibilityError("Unsupported model family.")

    return _cache_service(key, load)


def get_anomaly_inference_service() -> AnomalyInferenceService:
    """Follow the live production pointer while caching immutable versions."""
    return _get_anomaly_inference_service_for_selection(
        resolve_production_model_selection()
    )


def reset_anomaly_inference_service_cache_for_tests() -> None:
    """Clear the service wrapper only in the test environment."""
    from app.core.config import settings

    if settings.ENVIRONMENT != "test":
        raise RuntimeError("Inference-service cache reset is restricted to tests.")
    _clear_inference_cache()
