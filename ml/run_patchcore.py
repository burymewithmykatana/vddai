"""Run the reproducible, offline R1-02 PatchCore stages."""

import argparse
import csv
from io import StringIO
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
import os
from pathlib import Path, PurePosixPath
import platform
import re
import sqlite3
import sys
from time import perf_counter_ns
from typing import Literal

import numpy as np
import PIL
import sklearn
from threadpoolctl import threadpool_limits
import torch
from torchvision import __version__ as torchvision_version

from app.contracts.inference import classify_anomaly_score
from app.services.image_preprocessing_service import ImagePreprocessingService
from ml.data.build_manifest import (
    DatasetManifest,
    ManifestRecord,
    read_json_manifest,
    stable_sample_id,
)
from ml.data.process_manifest import resolve_manifest_path
from ml.evaluation import evaluate_image_level_scores
from ml.experiment_tracking import ExperimentTracker, TrackedArtifact
from ml.generate_feature_bank import calculate_manifest_fingerprint
from ml.patchcore import (
    CPU_THREADS,
    FEATURE_DIMENSION,
    IMAGE_SIZE,
    INTEROP_THREADS,
    PATCH_COUNT,
    PatchCoreError,
    PatchExtractor,
    PatchScorer,
    coreset_indices,
    effective_parameters,
    load_extractor,
    verified_checkpoint,
)
from ml.patchcore_artifacts import (
    BANK_FILE,
    CANDIDATE_FILE,
    CANDIDATE_MEMBERS,
    CANDIDATE_SCHEMA,
    EVALUATION_FILE,
    EVALUATION_SCHEMA,
    FIT_FILE,
    FIT_SCHEMA,
    SCORES_FILE,
    VALIDATION_FILE,
    VALIDATION_SCHEMA,
    WEIGHTS_FILE,
    Basis,
    Candidate,
    DatasetIdentity,
    Evaluation,
    Fit,
    SampleInput,
    Validation,
    ValidationScore,
    calibrate,
    candidate_id,
    canonical_json,
    disjoint_bytes,
    load_candidate,
    load_fit,
    member,
    read_record,
    sha256_bytes,
    sha256_file,
    staged_output,
    validate_calibration_inputs,
    validate_inputs,
    write_record,
)
from ml.track_baseline_experiment import resolve_clean_git_revision

PROJECT_ROOT = Path(__file__).resolve().parents[1]
APPROVED_MANIFEST = (
    "sha256:319e8c307f456b6d7f31c612970b56da0a51902b9e1901f7c00f838722290de4"
)
EXPERIMENT_NAME = "mvtec-ad-tile-patchcore-resnet18-cpu"
PREPROCESS = ImagePreprocessingService(
    target_width=IMAGE_SIZE, target_height=IMAGE_SIZE
)
SCORE_COLUMNS = (
    "sample_id",
    "source_path",
    "sha256",
    "split",
    "label",
    "class_name",
    "score",
    "prediction",
    "latency_ns",
)


@dataclass(frozen=True)
class TestScore:
    sample: SampleInput
    class_name: str
    score: float
    prediction: str
    latency_ns: int


def basis_for(manifest: DatasetManifest, revision: str) -> Basis:
    fingerprint = calculate_manifest_fingerprint(manifest)
    if fingerprint != APPROVED_MANIFEST:
        raise PatchCoreError(
            "Manifest does not match the approved MVTec AD tile snapshot."
        )
    return Basis(
        dataset=DatasetIdentity(
            name=manifest.dataset_name,
            category=manifest.category,
            version=manifest.dataset_version,
            manifest_fingerprint=fingerprint,
        ),
        code_revision=revision,
        parameters=effective_parameters(),
    )


def split_records(manifest: DatasetManifest, split: str) -> list[ManifestRecord]:
    records = [record for record in manifest.records if record.split == split]
    if not records:
        raise PatchCoreError(f"Manifest has no {split} images.")
    for record in records:
        parts = PurePosixPath(record.image_path).parts
        root = "test" if split == "test" else "train"
        if (
            len(parts) != 3
            or parts[:2] != (root, record.class_name)
            or any(part in {".", ".."} for part in parts)
            or "\\" in record.image_path
            or ":" in record.image_path
            or record.image_path != "/".join(parts)
            or record.sample_id != stable_sample_id(record.image_path)
            or type(record.label) is not int
            or record.label != int(record.class_name != "good")
            or record.is_anomaly is not bool(record.label)
            or (split != "test" and record.is_anomaly)
        ):
            raise PatchCoreError(
                f"Invalid sample identity or label in the {split} split."
            )
    if len({row.sample_id for row in records}) != len(records):
        raise PatchCoreError(f"Duplicate sample identities in the {split} split.")
    return records


def read_sample(
    record: ManifestRecord, dataset_root: Path
) -> tuple[SampleInput, bytes]:
    path = resolve_manifest_path(dataset_root, record.image_path)
    data = path.read_bytes()
    return (
        SampleInput(
            sample_id=record.sample_id,
            source_path=record.image_path,
            split=record.split,
            label=record.label,
            sha256=sha256_bytes(data),
        ),
        data,
    )


def patches(extractor: PatchExtractor, data: bytes) -> torch.Tensor:
    image = PREPROCESS.preprocess_bytes(data).array
    return extractor(torch.from_numpy(image).unsqueeze(0))[0]


def expect_inputs(inputs: list[SampleInput], records: list[ManifestRecord]) -> None:
    actual = [(row.sample_id, row.source_path, row.split, row.label) for row in inputs]
    expected = [
        (row.sample_id, row.image_path, row.split, row.label) for row in records
    ]
    if actual != expected:
        raise PatchCoreError(
            "Artifact inputs do not match the manifest split and order."
        )


def fit_bank(args: argparse.Namespace, manifest: DatasetManifest, basis: Basis) -> None:
    records = split_records(manifest, "train")
    with staged_output(args.output) as staged:
        extractor = load_extractor(args.weights)
        inputs = []
        features = np.empty((len(records) * PATCH_COUNT, FEATURE_DIMENSION), np.float32)
        for index, record in enumerate(records):
            sample, data = read_sample(record, args.dataset_root)
            inputs.append(sample)
            start = index * PATCH_COUNT
            features[start : start + PATCH_COUNT] = patches(extractor, data).numpy()
        rows = coreset_indices(features)
        np.savez(staged / BANK_FILE, features=features[rows], rows=rows)
        write_record(
            staged / FIT_FILE,
            Fit(
                schema_version=FIT_SCHEMA,
                basis=basis,
                inputs=inputs,
                bank_sha256=sha256_file(staged / BANK_FILE),
            ),
        )
        load_fit(staged)


def score_validation(
    args: argparse.Namespace, manifest: DatasetManifest, basis: Basis
) -> None:
    fit_path = member(args.fit, FIT_FILE)
    consumed_fit_sha256 = sha256_file(fit_path)
    fit, bank = load_fit(args.fit, expected_metadata=consumed_fit_sha256)
    if fit.basis != basis:
        raise PatchCoreError("Training bank does not match this manifest or revision.")
    expect_inputs(fit.inputs, split_records(manifest, "train"))
    records = split_records(manifest, "validation")
    train_digests = {sample.sha256 for sample in fit.inputs}
    with staged_output(args.output) as staged:
        extractor = load_extractor(args.weights)
        scorer = PatchScorer(bank)
        scores = []
        for record in records:
            sample, data = read_sample(record, args.dataset_root)
            if sample.sha256 in train_digests:
                raise PatchCoreError(
                    "Identical source bytes cross train and validation."
                )
            scores.append(
                ValidationScore(
                    sample=sample, score=scorer.score(patches(extractor, data))
                )
            )
        write_record(
            staged / VALIDATION_FILE,
            Validation(
                schema_version=VALIDATION_SCHEMA,
                basis=basis,
                fit_sha256=consumed_fit_sha256,
                scores=scores,
            ),
        )


def freeze(args: argparse.Namespace, manifest: DatasetManifest, basis: Basis) -> None:
    fit, _ = load_fit(args.fit)
    if fit.basis != basis:
        raise PatchCoreError("Training bank does not match this manifest or revision.")
    expect_inputs(fit.inputs, split_records(manifest, "train"))
    fit_path = member(args.fit, FIT_FILE)
    validation_path = member(args.validation, VALIDATION_FILE)
    validation = read_record(validation_path, Validation)
    validate_calibration_inputs(validation, fit, sha256_file(fit_path))
    expect_inputs(
        [row.sample for row in validation.scores], split_records(manifest, "validation")
    )
    with staged_output(args.output) as staged:
        for source in (fit_path, member(args.fit, BANK_FILE), validation_path):
            (staged / source.name).write_bytes(source.read_bytes())
        (staged / WEIGHTS_FILE).write_bytes(verified_checkpoint(args.weights))
        record = Candidate(
            schema_version=CANDIDATE_SCHEMA,
            basis=basis,
            candidate_id="sha256:" + "0" * 64,
            members={name: sha256_file(staged / name) for name in CANDIDATE_MEMBERS},
            calibration=calibrate(validation),
            frozen_at_utc=datetime.now(UTC).isoformat(),
        )
        record = record.model_copy(update={"candidate_id": candidate_id(record)})
        write_record(staged / CANDIDATE_FILE, record)
        load_candidate(staged)


def peak_resident_bytes() -> int:
    if sys.platform.startswith("linux"):
        from resource import RUSAGE_SELF, getrusage

        return int(getrusage(RUSAGE_SELF).ru_maxrss) * 1024
    if sys.platform != "win32":
        raise PatchCoreError("Peak resident memory is available on Linux and Windows.")

    from ctypes import POINTER, Structure, WinDLL, byref, c_size_t, sizeof
    from ctypes.wintypes import BOOL, DWORD, HANDLE

    class ProcessMemoryCounters(Structure):
        _fields_ = [
            ("cb", DWORD),
            ("PageFaultCount", DWORD),
            ("PeakWorkingSetSize", c_size_t),
            ("WorkingSetSize", c_size_t),
            ("QuotaPeakPagedPoolUsage", c_size_t),
            ("QuotaPagedPoolUsage", c_size_t),
            ("QuotaPeakNonPagedPoolUsage", c_size_t),
            ("QuotaNonPagedPoolUsage", c_size_t),
            ("PagefileUsage", c_size_t),
            ("PeakPagefileUsage", c_size_t),
        ]

    kernel = WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = HANDLE
    kernel.K32GetProcessMemoryInfo.argtypes = [
        HANDLE,
        POINTER(ProcessMemoryCounters),
        DWORD,
    ]
    kernel.K32GetProcessMemoryInfo.restype = BOOL
    counters = ProcessMemoryCounters()
    if not kernel.K32GetProcessMemoryInfo(
        kernel.GetCurrentProcess(), byref(counters), sizeof(counters)
    ):
        raise PatchCoreError("Peak resident memory could not be measured.")
    return int(counters.PeakWorkingSetSize)


def calculate_metrics(rows: list[TestScore], threshold: float) -> dict[str, object]:
    return asdict(
        evaluate_image_level_scores(
            test_scores=[row.score for row in rows],
            test_labels=[row.sample.label for row in rows],
            defect_types=[row.class_name for row in rows],
            threshold=threshold,
        )
    )


def latency_summary(rows: list[TestScore]) -> dict[str, float]:
    milliseconds = np.array([row.latency_ns for row in rows], dtype=np.float64) / 1e6
    return {
        "latency_p50_ms": float(np.quantile(milliseconds, 0.50, method="linear")),
        "latency_p95_ms": float(np.quantile(milliseconds, 0.95, method="linear")),
    }


def write_scores(path: Path, rows: list[TestScore]) -> None:
    with path.open("x", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=SCORE_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    **row.sample.model_dump(),
                    "class_name": row.class_name,
                    "score": row.score,
                    "prediction": row.prediction,
                    "latency_ns": row.latency_ns,
                }
            )


def timestamp(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None or stamp.utcoffset() != UTC.utcoffset(stamp):
        raise PatchCoreError("PatchCore timestamps must use UTC.")
    return stamp


def evaluate(args: argparse.Namespace, manifest: DatasetManifest, basis: Basis) -> None:
    records = split_records(manifest, "test")
    if sys.platform not in {"win32", "linux"}:
        raise PatchCoreError("PatchCore profiling requires Windows or Linux.")
    with staged_output(args.output) as staged:
        started = datetime.now(UTC)
        candidate_path = member(args.candidate, CANDIDATE_FILE)
        candidate_relative = (
            candidate_path.resolve().relative_to(PROJECT_ROOT).as_posix()
        )
        candidate_sha = sha256_file(candidate_path)
        load_start = perf_counter_ns()
        loaded = load_candidate(args.candidate)
        candidate, fit, validation = loaded.record, loaded.fit, loaded.validation
        if candidate.basis != basis or timestamp(candidate.frozen_at_utc) > started:
            raise PatchCoreError(
                "Candidate was not sealed for this manifest and revision."
            )
        expect_inputs(fit.inputs, split_records(manifest, "train"))
        validation_records = split_records(manifest, "validation")
        validation_inputs = [row.sample for row in validation.scores]
        expect_inputs(validation_inputs, validation_records)
        extractor = load_extractor(member(args.candidate, WEIGHTS_FILE))
        scorer = PatchScorer(loaded.features)
        cold_load_ms = (perf_counter_ns() - load_start) / 1e6

        warmup, warmup_data = read_sample(validation_records[0], args.dataset_root)
        if warmup != validation_inputs[0]:
            raise PatchCoreError(
                "Validation warmup image differs from the sealed input."
            )
        scorer.score(patches(extractor, warmup_data))

        # Seal all held-out source identities before scoring the first test image.
        test_inputs = [read_sample(record, args.dataset_root)[0] for record in records]
        disjoint_bytes(fit.inputs + validation_inputs, test_inputs)
        rows = []
        threshold = candidate.calibration.threshold
        for record, expected in zip(records, test_inputs, strict=True):
            sample, data = read_sample(record, args.dataset_root)
            if sample != expected:
                raise PatchCoreError("Held-out image changed after its preflight.")
            start = perf_counter_ns()
            score = scorer.score(patches(extractor, data))
            prediction = classify_anomaly_score(score=score, threshold=threshold).value
            rows.append(
                TestScore(
                    sample,
                    record.class_name,
                    score,
                    prediction,
                    perf_counter_ns() - start,
                )
            )
        metrics = calculate_metrics(rows, threshold)
        if sha256_file(candidate_path) != candidate_sha:
            raise PatchCoreError("The candidate changed during evaluation.")

        write_scores(staged / SCORES_FILE, rows)
        profile = {
            "device": "cpu",
            "batch_size": 1,
            "cpu": os.environ.get("PROCESSOR_IDENTIFIER")
            or platform.processor()
            or platform.machine(),
            "logical_cpu_count": os.cpu_count(),
            "cpu_threads": torch.get_num_threads(),
            "interop_threads": torch.get_num_interop_threads(),
            "platform": platform.platform(),
            "python": platform.python_version(),
            "torch": str(torch.__version__),
            "torchvision": torchvision_version,
            "numpy": np.__version__,
            "pillow": PIL.__version__,
            "scikit_learn": sklearn.__version__,
            "cold_package_load_ms": cold_load_ms,
            "peak_resident_bytes": peak_resident_bytes(),
            "warmup_sample_id": warmup.sample_id,
            **latency_summary(rows),
        }
        write_record(
            staged / EVALUATION_FILE,
            Evaluation(
                schema_version=EVALUATION_SCHEMA,
                basis=basis,
                run_id=args.output.name,
                candidate_id=candidate.candidate_id,
                candidate_path=candidate_relative,
                candidate_sha256=candidate_sha,
                test_scores_sha256=sha256_file(staged / SCORES_FILE),
                threshold=threshold,
                test_sample_count=len(rows),
                started_at_utc=started.isoformat(),
                completed_at_utc=datetime.now(UTC).isoformat(),
                metrics=metrics,
                profile=profile,
            ),
        )


def read_scores(path: Path, data: bytes | None = None) -> list[TestScore]:
    with StringIO(
        (data if data is not None else path.read_bytes()).decode("utf-8"), newline=""
    ) as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != SCORE_COLUMNS:
            raise PatchCoreError("PatchCore evaluation score columns are invalid.")
        rows = []
        for values in reader:
            if None in values or any(value is None for value in values.values()):
                raise PatchCoreError("Invalid PatchCore evaluation score row.")
            sample = SampleInput(
                sample_id=values["sample_id"],
                source_path=values["source_path"],
                sha256=values["sha256"],
                split=values["split"],
                label=int(values["label"]),
            )
            rows.append(
                TestScore(
                    sample,
                    values["class_name"],
                    float(values["score"]),
                    values["prediction"],
                    int(values["latency_ns"]),
                )
            )
    validate_inputs([row.sample for row in rows], "test")
    return rows


def record_evaluation(args: argparse.Namespace, revision: str) -> None:
    evaluation_path = member(args.evaluation, EVALUATION_FILE)
    evaluation = read_record(evaluation_path, Evaluation)
    candidate_path = member(PROJECT_ROOT, evaluation.candidate_path)
    artifact_path(candidate_path.parent, "freeze")
    if (
        candidate_path.name != CANDIDATE_FILE
        or sha256_file(candidate_path) != evaluation.candidate_sha256
    ):
        raise PatchCoreError("Evaluation candidate checksum does not match.")
    loaded = load_candidate(candidate_path.parent)
    candidate = loaded.record
    scores_path = member(args.evaluation, SCORES_FILE)
    score_bytes = scores_path.read_bytes()
    score_digest = sha256_bytes(score_bytes)
    if (
        candidate.basis != evaluation.basis
        or evaluation.basis.code_revision != revision
        or evaluation.basis.dataset.manifest_fingerprint != APPROVED_MANIFEST
        or evaluation.candidate_id != candidate.candidate_id
        or evaluation.threshold != candidate.calibration.threshold
        or score_digest != evaluation.test_scores_sha256
        or evaluation.run_id != args.evaluation.name
        or not (
            timestamp(candidate.frozen_at_utc)
            <= timestamp(evaluation.started_at_utc)
            <= timestamp(evaluation.completed_at_utc)
        )
    ):
        raise PatchCoreError(
            "Recorded evaluation lineage or score checksum is invalid."
        )
    rows = read_scores(scores_path, score_bytes)
    manifest = read_json_manifest(args.manifest)
    if basis_for(manifest, revision) != evaluation.basis:
        raise PatchCoreError("Evaluation manifest does not match the recorded basis.")
    records = split_records(manifest, "test")
    expect_inputs([row.sample for row in rows], records)
    if [row.class_name for row in rows] != [record.class_name for record in records]:
        raise PatchCoreError("Evaluation defect classes do not match the manifest.")
    disjoint_bytes(
        loaded.fit.inputs + [row.sample for row in loaded.validation.scores],
        [row.sample for row in rows],
    )
    if len(rows) != evaluation.test_sample_count or any(
        row.score < 0
        or row.latency_ns < 0
        or row.prediction
        != classify_anomaly_score(score=row.score, threshold=evaluation.threshold).value
        for row in rows
    ):
        raise PatchCoreError("Saved PatchCore evaluation scores are invalid.")
    metrics = calculate_metrics(rows, evaluation.threshold)
    if canonical_json(metrics) != canonical_json(evaluation.metrics):
        raise PatchCoreError("Saved PatchCore metrics do not match the test scores.")
    profile = evaluation.profile
    timing = latency_summary(rows)
    if (
        any(profile.get(name) != value for name, value in timing.items())
        or type(profile.get("peak_resident_bytes")) is not int
        or profile["peak_resident_bytes"] <= 0
        or profile.get("device") != "cpu"
        or profile.get("cpu_threads") != CPU_THREADS
        or profile.get("interop_threads") != INTEROP_THREADS
    ):
        raise PatchCoreError("Saved PatchCore profile is invalid.")
    artifacts = [
        TrackedArtifact(
            name,
            path.relative_to(PROJECT_ROOT).as_posix(),
            score_digest if name == "test_scores" else sha256_file(path),
            schema,
            "patchcore.resnet18_cpu.v1",
        )
        for name, path, schema in (
            ("candidate", candidate_path, CANDIDATE_SCHEMA),
            ("evaluation", evaluation_path, EVALUATION_SCHEMA),
            ("test_scores", scores_path, EVALUATION_SCHEMA),
        )
    ]
    tracker = ExperimentTracker(args.ledger)
    tracker.start_run(
        run_id=evaluation.run_id,
        experiment_name=EXPERIMENT_NAME,
        dataset_name=evaluation.basis.dataset.name,
        dataset_category=evaluation.basis.dataset.category,
        dataset_version=evaluation.basis.dataset.version,
        manifest_fingerprint=evaluation.basis.dataset.manifest_fingerprint,
        code_revision=revision,
        parameters={
            **evaluation.basis.parameters,
            "candidate_id": evaluation.candidate_id,
            "threshold_value": evaluation.threshold,
            "profile": profile,
        },
        started_at=timestamp(evaluation.started_at_utc),
    )
    threshold_metrics = metrics["threshold_metrics"]
    try:
        tracker.complete_run(
            evaluation.run_id,
            metrics={
                "roc_auc": metrics["roc_auc"],
                "average_precision": metrics["average_precision"],
                "precision": threshold_metrics["precision"],
                "recall": threshold_metrics["recall"],
                "f1": threshold_metrics["f1"],
                "false_positive_rate": threshold_metrics["false_positive_rate"],
                "peak_resident_bytes": profile["peak_resident_bytes"],
                **timing,
            },
            artifacts=artifacts,
            completed_at=timestamp(evaluation.completed_at_utc),
        )
    except (RuntimeError, sqlite3.Error):
        if tracker.get_run(evaluation.run_id)["status"] == "running":
            tracker.fail_run(
                evaluation.run_id, failure_reason="PatchCore ledger completion failed."
            )
        raise


OPERATIONS = {
    "fit": fit_bank,
    "score-validation": score_validation,
    "freeze": freeze,
    "evaluate": evaluate,
}
INPUTS = {
    "fit": ("dataset-root", "weights"),
    "score-validation": ("dataset-root", "weights", "fit"),
    "freeze": ("weights", "fit", "validation"),
    "evaluate": ("dataset-root", "candidate"),
}
ARTIFACT_DIRS = {
    "fit": "feature_banks",
    "score-validation": "anomaly_scores",
    "freeze": "models",
    "evaluate": "evaluations",
    "record-evaluation": "experiments",
}


def artifact_path(path: Path, operation: str) -> Path:
    root = PROJECT_ROOT / "artifacts" / ARTIFACT_DIRS[operation] / "patchcore"
    resolved = path.resolve()
    if not resolved.is_relative_to(root) or resolved == root:
        raise PatchCoreError(
            f"Expected an output below {root.relative_to(PROJECT_ROOT)}."
        )
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", resolved.name):
        raise PatchCoreError("Invalid PatchCore output name.")
    return resolved


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    stages = parser.add_subparsers(dest="operation", required=True)
    for operation, options in INPUTS.items():
        subparser = stages.add_parser(operation)
        for option in ("manifest", "output", *options):
            subparser.add_argument(f"--{option}", type=Path, required=True)
    record = stages.add_parser("record-evaluation")
    record.add_argument("--manifest", type=Path, required=True)
    record.add_argument("--evaluation", type=Path, required=True)
    record.add_argument("--ledger", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        revision = resolve_clean_git_revision(PROJECT_ROOT)
        if args.operation == "record-evaluation":
            args.ledger = artifact_path(args.ledger, args.operation)
            args.evaluation = artifact_path(args.evaluation, "evaluate")
            record_evaluation(args, revision)
        else:
            args.output = artifact_path(args.output, args.operation)
            for option, source in (
                ("fit", "fit"),
                ("validation", "score-validation"),
                ("candidate", "freeze"),
            ):
                if hasattr(args, option):
                    setattr(args, option, artifact_path(getattr(args, option), source))
            manifest = read_json_manifest(args.manifest)
            basis = basis_for(manifest, revision)
            torch.set_num_threads(CPU_THREADS)
            torch.set_num_interop_threads(INTEROP_THREADS)
            with threadpool_limits(limits=CPU_THREADS, user_api="blas"):
                OPERATIONS[args.operation](args, manifest, basis)
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"PatchCore {args.operation} failed: {exc}\n")
    print(f"PatchCore {args.operation} completed.")


if __name__ == "__main__":
    main()
