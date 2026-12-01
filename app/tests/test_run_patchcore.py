from argparse import Namespace
from dataclasses import replace
import json
import csv
from pathlib import Path

import pytest
import torch
from PIL import Image
from torch import nn

from app.services.model_package_loader import (
    ModelPackageCompatibilityError,
    ModelPackageLoader,
)
from ml import patchcore_artifacts, run_patchcore
from ml.data.build_manifest import DatasetManifest, ManifestRecord, stable_sample_id
from ml.experiment_tracking import ExperimentTracker, ExperimentTrackingError
from ml.generate_feature_bank import calculate_manifest_fingerprint
from ml.patchcore import FEATURE_DIMENSION, PATCH_COUNT, PatchCoreError

REVISION = "a" * 40


class SyntheticExtractor(nn.Module):
    def forward(self, images: torch.Tensor) -> torch.Tensor:
        features = torch.zeros((len(images), PATCH_COUNT, FEATURE_DIMENSION))
        features[:, :, 0] = images[:, 0, 0, 0, None]
        return features


def _image(root: Path, path: str, split: str, brightness: int) -> ManifestRecord:
    path_on_disk = root / path
    path_on_disk.parent.mkdir(exist_ok=True, parents=True)
    Image.new("RGB", (6, 6), (brightness, 0, 0)).save(path_on_disk)
    class_name = Path(path).parent.name
    anomaly = class_name != "good"
    return ManifestRecord(
        sample_id=stable_sample_id(path),
        image_path=path,
        split=split,
        label=int(anomaly),
        class_name=class_name,
        is_anomaly=anomaly,
        mask_path=None,
        width=6,
        height=6,
        image_format="PNG",
        mode="RGB",
    )


@pytest.fixture
def workflow(tmp_path, monkeypatch):
    root = tmp_path / "source"
    records = [
        _image(root, "train/good/000.png", "train", 10),
        _image(root, "train/good/001.png", "validation", 20),
        _image(root, "test/good/000.png", "test", 12),
        _image(root, "test/crack/000.png", "test", 220),
    ]
    manifest = DatasetManifest("MVTec AD", "tile", "b" * 64, 42, 0.2, records)
    monkeypatch.setattr(
        run_patchcore, "APPROVED_MANIFEST", calculate_manifest_fingerprint(manifest)
    )
    monkeypatch.setattr(run_patchcore, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(run_patchcore, "load_extractor", lambda _: SyntheticExtractor())
    checkpoint = b"synthetic checkpoint for contract tests"
    monkeypatch.setattr(run_patchcore, "verified_checkpoint", lambda _: checkpoint)
    monkeypatch.setattr(
        patchcore_artifacts,
        "WEIGHTS_SHA256",
        patchcore_artifacts.sha256_bytes(checkpoint),
    )
    monkeypatch.setattr(run_patchcore.torch, "get_num_threads", lambda: 2)
    monkeypatch.setattr(run_patchcore.torch, "get_num_interop_threads", lambda: 1)
    monkeypatch.setattr(run_patchcore, "peak_resident_bytes", lambda: 12_345)
    artifacts = tmp_path / "artifacts"
    paths = Namespace(
        dataset_root=root,
        weights=tmp_path / "weights.bin",
        fit=artifacts / "feature_banks/patchcore/test",
        validation=artifacts / "anomaly_scores/patchcore/test",
        candidate=artifacts / "models/patchcore/test",
        evaluation=artifacts / "evaluations/patchcore/test",
        ledger=artifacts / "experiments/patchcore/ledger.sqlite3",
    )
    paths.manifest = tmp_path / "manifest.json"
    from ml.data.build_manifest import write_json_manifest

    write_json_manifest(manifest, paths.manifest)
    return paths, manifest, run_patchcore.basis_for(manifest, REVISION)


def _fit(paths, manifest, basis):
    run_patchcore.fit_bank(Namespace(**vars(paths), output=paths.fit), manifest, basis)


def _prepare(workflow):
    paths, manifest, basis = workflow
    _fit(paths, manifest, basis)
    run_patchcore.score_validation(
        Namespace(**vars(paths), output=paths.validation), manifest, basis
    )
    run_patchcore.freeze(
        Namespace(**vars(paths), output=paths.candidate), manifest, basis
    )


def test_offline_stages_keep_split_provenance_and_record_frozen_metrics(workflow):
    paths, manifest, basis = workflow
    held_out = paths.dataset_root / "test"
    hidden = paths.dataset_root / "test-hidden"
    held_out.rename(hidden)
    _prepare(workflow)
    held_out = hidden.rename(held_out)

    frozen = patchcore_artifacts.load_candidate(paths.candidate)
    assert [row.source_path for row in frozen.fit.inputs] == ["train/good/000.png"]
    assert [row.sample.source_path for row in frozen.validation.scores] == [
        "train/good/001.png"
    ]
    assert frozen.record.calibration.threshold == frozen.validation.scores[0].score

    run_patchcore.evaluate(
        Namespace(**vars(paths), output=paths.evaluation), manifest, basis
    )
    scores = run_patchcore.read_scores(
        paths.evaluation / patchcore_artifacts.SCORES_FILE
    )
    assert [row.prediction for row in scores] == ["normal", "anomalous"]
    assert scores[0].score < frozen.record.calibration.threshold < scores[1].score
    assert (
        run_patchcore.classify_anomaly_score(
            score=frozen.record.calibration.threshold,
            threshold=frozen.record.calibration.threshold,
        ).value
        == "normal"
    )

    held_out.rename(hidden)
    run_patchcore.record_evaluation(paths, REVISION)
    entry = ExperimentTracker(paths.ledger).get_run("test")
    assert entry["status"] == "completed"
    assert entry["metrics"]["roc_auc"] == 1.0
    assert entry["metrics"]["peak_resident_bytes"] == 12_345.0
    assert {artifact["name"] for artifact in entry["artifacts"]} == {
        "candidate",
        "evaluation",
        "test_scores",
    }
    with pytest.raises(ExperimentTrackingError, match="already exists"):
        run_patchcore.record_evaluation(paths, REVISION)


def test_wrong_split_label_is_rejected_before_opening_input(workflow, monkeypatch):
    paths, manifest, basis = workflow
    wrong = replace(manifest.records[0], label=1, is_anomaly=True)
    manifest = replace(manifest, records=[wrong, *manifest.records[1:]])

    def no_read(*args):
        pytest.fail("An invalid training record must fail before image access.")

    monkeypatch.setattr(run_patchcore, "read_sample", no_read)
    with pytest.raises(PatchCoreError, match="train split"):
        _fit(paths, manifest, basis)
    assert not paths.fit.exists()


def test_validation_rejects_matching_train_bytes_without_publishing(workflow):
    paths, manifest, basis = workflow
    _fit(paths, manifest, basis)
    train = paths.dataset_root / manifest.records[0].image_path
    validation = paths.dataset_root / manifest.records[1].image_path
    validation.write_bytes(train.read_bytes())

    with pytest.raises(PatchCoreError, match="train and validation"):
        run_patchcore.score_validation(
            Namespace(**vars(paths), output=paths.validation), manifest, basis
        )
    assert not paths.validation.exists()
    assert not (paths.validation.parent / ".test.lock").exists()


def test_test_duplicate_is_refused_before_any_official_image_is_scored(
    workflow, monkeypatch
):
    paths, manifest, basis = workflow
    _prepare(workflow)
    duplicate = paths.dataset_root / manifest.records[-1].image_path
    train = paths.dataset_root / manifest.records[0].image_path
    duplicate.write_bytes(train.read_bytes())
    values = []
    original = run_patchcore.patches

    def monitor(extractor, data):
        values.append(patchcore_artifacts.sha256_bytes(data))
        return original(extractor, data)

    monkeypatch.setattr(run_patchcore, "patches", monitor)
    with pytest.raises(PatchCoreError, match="cross dataset splits"):
        run_patchcore.evaluate(
            Namespace(**vars(paths), output=paths.evaluation), manifest, basis
        )
    validation = paths.dataset_root / manifest.records[1].image_path
    assert values == [patchcore_artifacts.sha256_file(validation)]
    assert not paths.evaluation.exists()


def test_corrupt_bank_fails_before_any_dataset_access(workflow, monkeypatch):
    paths, manifest, basis = workflow
    _prepare(workflow)
    with (paths.candidate / patchcore_artifacts.BANK_FILE).open("ab") as artifact:
        artifact.write(b"corrupt")

    def no_read(*args):
        pytest.fail("Candidate checks must precede image access.")

    monkeypatch.setattr(run_patchcore, "read_sample", no_read)
    with pytest.raises(PatchCoreError, match="bank checksum"):
        run_patchcore.evaluate(
            Namespace(**vars(paths), output=paths.evaluation), manifest, basis
        )
    assert not paths.evaluation.exists()


def test_existing_output_rejected_and_candidate_identity_is_time_independent(workflow):
    paths, manifest, basis = workflow
    _prepare(workflow)
    candidate = patchcore_artifacts.load_candidate(paths.candidate).record
    assert candidate.candidate_id == patchcore_artifacts.candidate_id(
        candidate.model_copy(update={"frozen_at_utc": "2026-12-02T00:00:00+00:00"})
    )
    with pytest.raises(PatchCoreError, match="already exists"):
        run_patchcore.freeze(
            Namespace(**vars(paths), output=paths.candidate), manifest, basis
        )
    assert patchcore_artifacts.load_candidate(paths.candidate).record == candidate


def test_missing_schema_and_production_incompatibility_are_explicit(workflow):
    paths, _, _ = workflow
    _prepare(workflow)
    manifest_path = paths.candidate / patchcore_artifacts.CANDIDATE_FILE
    with pytest.raises(ModelPackageCompatibilityError, match="schema"):
        ModelPackageLoader(
            package_manifest_path=manifest_path, feature_bank_dir=paths.candidate
        ).load()
    metadata = json.loads(manifest_path.read_text(encoding="utf-8"))
    del metadata["schema_version"]
    manifest_path.write_text(json.dumps(metadata), encoding="utf-8")
    with pytest.raises(PatchCoreError, match="metadata"):
        patchcore_artifacts.load_candidate(paths.candidate)


def test_rehashed_candidate_cannot_substitute_a_threshold(workflow):
    paths, _, _ = workflow
    _prepare(workflow)
    manifest_path = paths.candidate / patchcore_artifacts.CANDIDATE_FILE
    candidate = patchcore_artifacts.load_candidate(paths.candidate).record
    changed = candidate.model_copy(
        update={
            "calibration": candidate.calibration.model_copy(
                update={"threshold": candidate.calibration.threshold + 1}
            )
        }
    )
    changed = changed.model_copy(
        update={"candidate_id": patchcore_artifacts.candidate_id(changed)}
    )
    manifest_path.write_text(changed.model_dump_json(), encoding="utf-8")
    with pytest.raises(PatchCoreError, match="calibrated threshold"):
        patchcore_artifacts.load_candidate(paths.candidate)


def test_reported_metrics_must_match_scores_before_recording(workflow):
    paths, manifest, basis = workflow
    _prepare(workflow)
    run_patchcore.evaluate(
        Namespace(**vars(paths), output=paths.evaluation), manifest, basis
    )
    report = paths.evaluation / patchcore_artifacts.EVALUATION_FILE
    payload = json.loads(report.read_text(encoding="utf-8"))
    payload["metrics"]["roc_auc"] = 0.0
    report.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(PatchCoreError, match="metrics do not match"):
        run_patchcore.record_evaluation(paths, REVISION)
    assert not paths.ledger.exists()


@pytest.mark.parametrize(
    "mutation", ["substitute", "missing", "extra", "reorder", "label", "class"]
)
def test_import_rejects_self_consistent_non_manifest_rows(workflow, mutation):
    paths, manifest, basis = workflow
    _prepare(workflow)
    run_patchcore.evaluate(
        Namespace(**vars(paths), output=paths.evaluation), manifest, basis
    )
    scores_path = paths.evaluation / patchcore_artifacts.SCORES_FILE
    with scores_path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    if mutation == "substitute":
        rows[0]["sample_id"] = "c" * 16
        rows[0]["source_path"] = "test/good/other.png"
    elif mutation == "missing":
        rows.pop()
    elif mutation == "extra":
        extra = dict(rows[0])
        extra["sample_id"] = "c" * 16
        extra["source_path"] = "test/good/other.png"
        rows.append(extra)
    elif mutation == "reorder":
        rows.reverse()
    elif mutation == "label":
        rows[0]["label"] = "1"
    else:
        rows[0]["class_name"] = "wrong"
    with scores_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=run_patchcore.SCORE_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    report_path = paths.evaluation / patchcore_artifacts.EVALUATION_FILE
    report = json.loads(report_path.read_text())
    report["test_scores_sha256"] = patchcore_artifacts.sha256_file(scores_path)
    report["test_sample_count"] = len(rows)
    report_path.write_text(json.dumps(report))
    with pytest.raises(PatchCoreError):
        run_patchcore.record_evaluation(paths, REVISION)
    assert not paths.ledger.exists()


def test_validation_scores_bind_consumed_fit_when_bank_replaced(
    workflow, monkeypatch, tmp_path
):
    paths, manifest, basis = workflow
    _fit(paths, manifest, basis)
    original = run_patchcore.load_extractor

    def replace_fit(weights):
        extractor = original(weights)
        metadata = paths.fit / patchcore_artifacts.FIT_FILE
        payload = json.loads(metadata.read_text())
        payload["inputs"][0]["sha256"] = "sha256:" + "c" * 64
        metadata.write_text(json.dumps(payload))
        return extractor

    monkeypatch.setattr(run_patchcore, "load_extractor", replace_fit)
    run_patchcore.score_validation(
        Namespace(**vars(paths), output=paths.validation), manifest, basis
    )
    with pytest.raises(PatchCoreError, match="validation scores do not match"):
        run_patchcore.freeze(
            Namespace(**vars(paths), output=paths.candidate), manifest, basis
        )
    assert not paths.candidate.exists()
