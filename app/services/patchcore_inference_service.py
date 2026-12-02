"""Trusted online adapter for the sealed R1-02 PatchCore candidate."""

from pathlib import Path
import time

import torch

from app.contracts.inference import (
    AnomalyInferenceResult,
    PatchCoreInferencePackageLineage,
    classify_anomaly_score,
)
from app.services.image_preprocessing_service import image_preprocessing_service
from app.services.metrics_service import log_metrics_failure
from app.services.model_package_loader import ModelPackageCompatibilityError
from app.services.promoted_model_resolver import PinnedModelSelection
from app.services.quality_monitor import quality_observer
from ml.patchcore import (
    PatchScorer,
    WEIGHTS_REVISION,
    extractor_from_verified_checkpoint,
)
from app.services.patchcore_cpu import require_patchcore_profile
from ml.patchcore_artifacts import WEIGHTS_FILE, load_candidate


class PatchCoreInferenceService:
    def __init__(
        self, selection: PinnedModelSelection, *, repository_root: Path
    ) -> None:
        candidate = selection.candidate
        root = repository_root.resolve()
        manifest = (root / candidate.package_manifest_path).resolve()
        try:
            require_patchcore_profile()
            manifest.relative_to(root)
            if manifest.name != "candidate.json":
                raise ValueError("PatchCore candidate manifest name is invalid.")
            loaded = load_candidate(
                manifest.parent,
                expected_manifest_sha256=selection.package_manifest_sha256,
                retain_checkpoint=True,
            )
            basis = loaded.record.basis
            dataset = basis.dataset
            if (
                dataset.name != candidate.dataset_name
                or dataset.category != candidate.dataset_category
                or dataset.version != candidate.dataset_version
                or dataset.manifest_fingerprint != candidate.manifest_fingerprint
                or loaded.fit.bank_sha256 != candidate.feature_bank_sha256
                or basis.code_revision != candidate.code_revision
                or (root / candidate.feature_bank_dir).resolve() != manifest.parent
            ):
                raise ValueError(
                    "PatchCore registry and sealed candidate lineage differ."
                )
            self.lineage = PatchCoreInferencePackageLineage(
                contract_schema_version="vddai.production_inference.v2",
                schema_version="vddai.inference_package.patchcore.v2",
                package_id=candidate.package_id,
                registry_model_version=candidate.model_version,
                package_manifest_sha256=candidate.package_manifest_sha256,
                preprocessing_schema_version="vddai.preprocessing.rgb_chw_bilinear.v1",
                dataset_name=dataset.name,
                dataset_category=dataset.category,
                dataset_version=dataset.version,
                manifest_fingerprint=dataset.manifest_fingerprint,
                candidate_id=loaded.record.candidate_id,
                weights_source_revision=WEIGHTS_REVISION,
                weights_sha256=loaded.record.members[WEIGHTS_FILE],
                feature_layers=("layer2", "layer3"),
                feature_dimension=384,
                patch_grid=(28, 28),
                bank_sha256=loaded.fit.bank_sha256,
                bank_schema_version=loaded.fit.schema_version,
                training_sample_count=len(loaded.fit.inputs),
                coreset_parameters=basis.parameters["coreset"],
                scorer_distance="euclidean",
                scorer_aggregation="maximum_patch_distance_with_support_reweighting",
                support_neighbors=9,
                threshold_policy=loaded.record.calibration.threshold_policy,
                threshold_quantile=loaded.record.calibration.quantile,
                threshold_value=loaded.record.calibration.threshold,
                validation_artifact_sha256=loaded.record.members["validation.json"],
            )
            if loaded.checkpoint is None:
                raise ValueError("Verified PatchCore checkpoint is unavailable.")
            self.extractor = extractor_from_verified_checkpoint(loaded.checkpoint)
            self.scorer = PatchScorer(loaded.features)
        except (OSError, KeyError, ValueError, RuntimeError) as exc:
            raise ModelPackageCompatibilityError(
                "PatchCore package validation failed."
            ) from exc

    def predict(self, image: bytes | str | Path) -> AnomalyInferenceResult:
        require_patchcore_profile()
        started = time.perf_counter()
        preprocessed = (
            image_preprocessing_service.preprocess_bytes(image)
            if isinstance(image, bytes)
            else image_preprocessing_service.preprocess(image)
        )
        patches = self.extractor(torch.from_numpy(preprocessed.array).unsqueeze(0))
        score = self.scorer.score(patches[0])
        result = AnomalyInferenceResult(
            predicted_label=classify_anomaly_score(
                score=score, threshold=self.lineage.threshold_value
            ),
            anomaly_score=score,
            threshold=self.lineage.threshold_value,
            model_version=self.lineage.package_id,
            model_lineage=self.lineage,
            latency_ms=max(0, round((time.perf_counter() - started) * 1000)),
        )
        observe = quality_observer.get()
        if observe is not None:
            try:
                observe(preprocessed, result)
            except Exception:
                log_metrics_failure("worker")
        return result
