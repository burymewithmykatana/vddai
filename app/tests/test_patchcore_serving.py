"""Synthetic sealed-candidate parity and bounded cache regressions."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
import os
import subprocess
import sys

import pytest
import torch

from app.contracts.model_registry import (
    ModelCandidateV2,
    build_model_version,
    patchcore_package_id,
)
from app.services import anomaly_inference_service, patchcore_inference_service
from app.services.promoted_model_resolver import PinnedModelSelection
from app.tests.test_run_patchcore import SyntheticExtractor, _prepare, workflow
from ml.patchcore_artifacts import load_candidate, sha256_file


def _selection(directory: Path):
    sealed = load_candidate(directory)
    digest = sha256_file(directory / "candidate.json")
    package_id = patchcore_package_id(digest)
    dataset = sealed.record.basis.dataset
    root = directory.parents[3]
    candidate = ModelCandidateV2(
        model_family="patchcore",
        model_version=build_model_version(
            package_id=package_id, package_manifest_sha256=digest
        ),
        package_id=package_id,
        experiment_run_id="synthetic-parity",
        package_manifest_path=(directory / "candidate.json")
        .relative_to(root)
        .as_posix(),
        package_manifest_sha256=digest,
        feature_bank_dir=directory.relative_to(root).as_posix(),
        feature_bank_sha256=sealed.fit.bank_sha256,
        dataset_name=dataset.name,
        dataset_category=dataset.category,
        dataset_version=dataset.version,
        manifest_fingerprint=dataset.manifest_fingerprint,
        code_revision=sealed.record.basis.code_revision,
        metrics={
            "values": {
                "validation_false_positive_rate": sealed.record.calibration.estimated_validation_false_positive_rate
            }
        },
        registered_by="synthetic-test",
        registered_at=datetime.now(UTC),
    )
    return sealed, PinnedModelSelection(
        candidate.model_version, package_id, digest, candidate
    )


def test_synthetic_candidate_matches_offline_validation(workflow, monkeypatch):
    paths, _, _ = workflow
    _prepare(workflow)
    sealed, selection = _selection(paths.candidate)
    root = paths.candidate.parents[3]
    monkeypatch.setattr(
        patchcore_inference_service,
        "extractor_from_verified_checkpoint",
        lambda _: SyntheticExtractor(),
    )
    from app.services.patchcore_cpu import initialize_patchcore_profile

    assert initialize_patchcore_profile()
    adapter = patchcore_inference_service.PatchCoreInferenceService(
        selection,
        repository_root=root,
    )
    validation = sealed.validation.scores[0]
    content = (paths.dataset_root / validation.sample.source_path).read_bytes()
    preprocessed = (
        patchcore_inference_service.image_preprocessing_service.preprocess_bytes(
            content
        )
    )
    assert torch.equal(
        adapter.extractor(torch.from_numpy(preprocessed.array).unsqueeze(0)),
        SyntheticExtractor()(torch.from_numpy(preprocessed.array).unsqueeze(0)),
    )
    result = adapter.predict(content)
    assert result.anomaly_score == pytest.approx(validation.score, rel=1e-6, abs=1e-6)
    assert result.threshold == sealed.record.calibration.threshold
    assert result.predicted_label.value == (
        "anomalous" if validation.score > result.threshold else "normal"
    )
    assert result.model_lineage.candidate_id == sealed.record.candidate_id


def test_cache_serializes_loads_and_does_not_evict_on_failure():
    anomaly_inference_service._clear_inference_cache()
    calls = []
    keys = [(f"version-{i}", f"package-{i}", f"digest-{i}") for i in range(3)]

    def factory():
        calls.append(1)
        return object()

    with ThreadPoolExecutor(max_workers=4) as pool:
        values = list(
            pool.map(
                lambda _: anomaly_inference_service._cache_service(keys[0], factory),
                range(8),
            )
        )
    assert len(calls) == 1 and all(value is values[0] for value in values)
    second = anomaly_inference_service._cache_service(keys[1], factory)
    with pytest.raises(ValueError):
        anomaly_inference_service._cache_service(
            keys[2], lambda: (_ for _ in ()).throw(ValueError("failure"))
        )
    assert anomaly_inference_service._cache_service(keys[1], factory) is second
    assert len(anomaly_inference_service._inference_cache) == 2
    anomaly_inference_service._clear_inference_cache()


@pytest.mark.parametrize(
    "member",
    ["candidate.json", "fit.json", "validation.json", "bank.npz", "weights.bin"],
)
def test_adapter_rejects_changed_member_after_selection(workflow, monkeypatch, member):
    from app.services.model_package_loader import ModelPackageCompatibilityError
    from app.services.patchcore_cpu import initialize_patchcore_profile

    paths, _, _ = workflow
    _prepare(workflow)
    _, selection = _selection(paths.candidate)
    changed = paths.candidate / member
    changed.write_bytes(changed.read_bytes() + b" ")
    monkeypatch.setattr(
        patchcore_inference_service,
        "extractor_from_verified_checkpoint",
        lambda _: pytest.fail("consumed replacement"),
    )
    assert initialize_patchcore_profile()
    with pytest.raises(
        ModelPackageCompatibilityError, match="package validation failed"
    ):
        patchcore_inference_service.PatchCoreInferenceService(
            selection, repository_root=paths.candidate.parents[3]
        )


def _exercise_fresh_process(candidate_dir: Path, dataset: Path, order: str) -> None:
    from unittest.mock import patch
    from app.services.patchcore_cpu import require_patchcore_profile
    from app.services.model_package_loader import ModelPackageCompatibilityError
    from app.tests.test_model_package_loader import create_loader, write_package_fixture
    from app.services.anomaly_inference_service import AnomalyInferenceService
    from ml import patchcore_artifacts
    from tempfile import TemporaryDirectory

    if order.startswith("baseline"):
        from contextlib import nullcontext
        from app.workers import prediction_worker

        with patch.object(prediction_worker, "run_forever") as poll, patch.object(
            prediction_worker, "serve_metrics", return_value=nullcontext(None)
        ):
            prediction_worker.main()
            poll.assert_called_once()
    else:
        from scripts import registry_maintenance

        with patch.object(
            sys, "argv", ["registry_maintenance", "--help"]
        ), pytest.raises(SystemExit) as done:
            registry_maintenance.main()
        assert done.value.code == 0
    require_patchcore_profile()
    with TemporaryDirectory(dir=candidate_dir.parent) as temp, patch.object(
        patchcore_artifacts,
        "WEIGHTS_SHA256",
        sha256_file(candidate_dir / "weights.bin"),
    ), patch.object(
        patchcore_inference_service,
        "extractor_from_verified_checkpoint",
        return_value=SyntheticExtractor(),
    ):
        sealed, selection = _selection(candidate_dir)
        sample = sealed.validation.scores[0]
        image = (dataset / sample.sample.source_path).read_bytes()
        baseline_fixture = write_package_fixture(Path(temp))
        for family in order.split(","):
            if family == "baseline":
                baseline = AnomalyInferenceService(
                    package=create_loader(baseline_fixture).load()
                )
                baseline.predict(image)
            else:
                adapter = patchcore_inference_service.PatchCoreInferenceService(
                    selection, repository_root=candidate_dir.parents[3]
                )
                assert adapter.predict(image).anomaly_score == pytest.approx(
                    sample.score, abs=1e-6, rel=1e-6
                )
            require_patchcore_profile()
        torch.set_num_threads(1)
        with pytest.raises(ModelPackageCompatibilityError):
            adapter.predict(image)
        assert baseline.predict(image).model_version == baseline.package.package_id


@pytest.mark.parametrize("order", ["baseline,patchcore", "patchcore,baseline"])
def test_fresh_cpu_profile_and_family_isolation(workflow, order):
    paths, _, _ = workflow
    _prepare(workflow)
    environment = {
        k: v
        for k, v in os.environ.items()
        if k
        not in {
            "OMP_NUM_THREADS",
            "MKL_NUM_THREADS",
            "OPENBLAS_NUM_THREADS",
            "BLIS_NUM_THREADS",
            "VECLIB_MAXIMUM_THREADS",
        }
    }
    subprocess.run(
        [
            sys.executable,
            "-c",
            "from pathlib import Path\n"
            "import sys\n"
            "sys.path.insert(0, str(Path.cwd()))\n"
            "from app.tests.test_patchcore_serving import _exercise_fresh_process\n"
            "_exercise_fresh_process(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])",
            str(paths.candidate),
            str(paths.dataset_root),
            order,
        ],
        env=environment,
        check=True,
        timeout=90,
    )


def test_patchcore_uses_verified_checkpoint_after_path_replacement(
    workflow, monkeypatch
):
    from app.services.patchcore_cpu import initialize_patchcore_profile

    paths, _, _ = workflow
    _prepare(workflow)
    sealed, selection = _selection(paths.candidate)
    path = paths.candidate / "weights.bin"
    expected = path.read_bytes()

    def replace_checkpoint_then_initialize(snapshot):
        path.write_bytes(b"substituted checkpoint")
        assert snapshot == expected
        return SyntheticExtractor()

    monkeypatch.setattr(
        patchcore_inference_service,
        "extractor_from_verified_checkpoint",
        replace_checkpoint_then_initialize,
    )
    assert initialize_patchcore_profile()
    adapter = patchcore_inference_service.PatchCoreInferenceService(
        selection, repository_root=paths.candidate.parents[3]
    )
    assert adapter.lineage.weights_sha256 == sealed.record.members["weights.bin"]
