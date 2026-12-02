"""Versioned, checksummed artifacts for the offline PatchCore workflow."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from hashlib import file_digest, sha256
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import Annotated, Literal
from zipfile import BadZipFile, ZipFile

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from ml.patchcore import (
    CORESET_CAP,
    FEATURE_DIMENSION,
    PATCH_COUNT,
    WEIGHTS_SHA256,
    PatchCoreError,
    effective_parameters,
)
from ml.select_threshold import DEFAULT_QUANTILE
from ml.threshold_selector import NormalValidationQuantileThresholdSelector

FIT_SCHEMA = "vddai.patchcore.bank.v1"
VALIDATION_SCHEMA = "vddai.patchcore.validation_scores.v1"
CANDIDATE_SCHEMA = "vddai.patchcore.candidate.v1"
EVALUATION_SCHEMA = "vddai.patchcore.evaluation.v1"
FIT_FILE = "fit.json"
BANK_FILE = "bank.npz"
VALIDATION_FILE = "validation.json"
WEIGHTS_FILE = "weights.bin"
CANDIDATE_FILE = "candidate.json"
EVALUATION_FILE = "evaluation.json"
SCORES_FILE = "test-scores.csv"
CANDIDATE_MEMBERS = {FIT_FILE, BANK_FILE, VALIDATION_FILE, WEIGHTS_FILE}

Digest = Annotated[str, StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$")]
Revision = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]
Nonnegative = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class DatasetIdentity(Record):
    name: Literal["MVTec AD"]
    category: Literal["tile"]
    version: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    manifest_fingerprint: Digest


class Basis(Record):
    dataset: DatasetIdentity
    code_revision: Revision
    parameters: dict[str, object]


class SampleInput(Record):
    sample_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")]
    source_path: str = Field(min_length=1)
    sha256: Digest
    split: Literal["train", "validation", "test"]
    label: int = Field(ge=0, le=1)


class ValidationScore(Record):
    sample: SampleInput
    score: Nonnegative


class Fit(Record):
    schema_version: Literal["vddai.patchcore.bank.v1"]
    basis: Basis
    inputs: list[SampleInput] = Field(min_length=1)
    bank_sha256: Digest


class Validation(Record):
    schema_version: Literal["vddai.patchcore.validation_scores.v1"]
    basis: Basis
    fit_sha256: Digest
    scores: list[ValidationScore] = Field(min_length=1)


class Calibration(Record):
    threshold: Nonnegative
    quantile: Literal[0.95]
    validation_sample_count: int = Field(gt=0)
    score_summary: dict[str, Nonnegative]
    estimated_validation_false_positive_rate: float = Field(ge=0, le=1)
    threshold_policy: Literal["normal_validation_quantile"]


class Candidate(Record):
    schema_version: Literal["vddai.patchcore.candidate.v1"]
    basis: Basis
    candidate_id: Digest
    members: dict[str, Digest]
    calibration: Calibration
    frozen_at_utc: str


class Evaluation(Record):
    schema_version: Literal["vddai.patchcore.evaluation.v1"]
    basis: Basis
    run_id: str = Field(min_length=1)
    candidate_id: Digest
    candidate_path: str = Field(min_length=1)
    candidate_sha256: Digest
    test_scores_sha256: Digest
    threshold: Nonnegative
    test_sample_count: int = Field(gt=0)
    started_at_utc: str
    completed_at_utc: str
    metrics: dict[str, object]
    profile: dict[str, object]


@dataclass(frozen=True)
class LoadedCandidate:
    record: Candidate
    fit: Fit
    validation: Validation
    features: np.ndarray
    checkpoint: bytes | None


def canonical_json(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    with path.open("rb") as handle:
        return "sha256:" + file_digest(handle, "sha256").hexdigest()


def member(root: Path, relative_name: str) -> Path:
    relative = PurePosixPath(relative_name)
    path = root / relative
    if (
        relative.is_absolute()
        or not relative.parts
        or ".." in relative.parts
        or "\\" in relative_name
        or ":" in relative_name
        or path.is_symlink()
        or not path.resolve().is_relative_to(root.resolve())
        or not path.is_file()
    ):
        raise PatchCoreError(f"Invalid PatchCore artifact member: {relative_name}.")
    return path


def read_record[Schema: Record](
    path: Path, schema: type[Schema], expected_sha256: str | None = None
) -> Schema:
    try:
        with path.open("rb") as handle:
            data = handle.read(16_000_001)
        if len(data) > 16_000_000:
            raise PatchCoreError(
                f"PatchCore {path.name} exceeds its metadata size limit."
            )
        if expected_sha256 is not None and sha256_bytes(data) != expected_sha256:
            raise PatchCoreError(f"PatchCore checksum mismatch for {path.name}.")
        return schema.model_validate_json(data)
    except (OSError, ValidationError) as exc:
        raise PatchCoreError(f"Invalid PatchCore {path.name} metadata.") from exc


def write_record(path: Path, record: Record) -> None:
    with path.open("xb") as handle:
        handle.write(canonical_json(record.model_dump(mode="json")) + b"\n")


@contextmanager
def staged_output(output: Path) -> Iterator[Path]:
    """Reserve a fresh output and publish its completed directory together."""
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    reservation = output.with_name(f".{output.name}.lock")
    try:
        with reservation.open("x"):
            pass
    except FileExistsError as exc:
        raise PatchCoreError("PatchCore output is already reserved.") from exc
    try:
        if output.exists():
            raise PatchCoreError("PatchCore output already exists.")
        with TemporaryDirectory(dir=output.parent, prefix=f".{output.name}-") as temp:
            staged = Path(temp) / "output"
            staged.mkdir()
            yield staged
            if output.exists():
                raise PatchCoreError("PatchCore output already exists.")
            staged.rename(output)
    finally:
        reservation.unlink()


def validate_basis(basis: Basis) -> None:
    if canonical_json(basis.parameters) != canonical_json(effective_parameters()):
        raise PatchCoreError("PatchCore parameters do not match the frozen design.")


def validate_inputs(inputs: list[SampleInput], split: str) -> None:
    if split not in {"train", "validation", "test"} or any(
        item.split != split or (split != "test" and item.label != 0) for item in inputs
    ):
        raise PatchCoreError(
            f"Attempted to use an invalid sample in the {split} split."
        )
    if len({item.sample_id for item in inputs}) != len(inputs) or len(
        {item.source_path for item in inputs}
    ) != len(inputs):
        raise PatchCoreError(f"Duplicate sample identities in the {split} split.")


def disjoint_bytes(first: list[SampleInput], second: list[SampleInput]) -> None:
    if {item.sha256 for item in first}.intersection(item.sha256 for item in second):
        raise PatchCoreError("Identical source bytes cross dataset splits.")


def load_fit(
    root: Path,
    *,
    expected_metadata: str | None = None,
    expected_bank: str | None = None,
) -> tuple[Fit, np.ndarray]:
    fit = read_record(member(root, FIT_FILE), Fit, expected_metadata)
    if expected_bank is not None and fit.bank_sha256 != expected_bank:
        raise PatchCoreError(
            "PatchCore candidate bank checksum does not match its metadata."
        )
    validate_basis(fit.basis)
    validate_inputs(fit.inputs, "train")
    bank_path = member(root, BANK_FILE)
    with bank_path.open("rb") as handle:
        data = handle.read(2_001_001)
    if len(data) > 2_001_000 or sha256_bytes(data) != fit.bank_sha256:
        raise PatchCoreError("PatchCore bank checksum or size does not match.")
    try:
        archive_file = BytesIO(data)
        with ZipFile(archive_file) as archive:
            items = archive.infolist()
            if (
                len(items) != 2
                or {item.filename for item in items} != {"features.npy", "rows.npy"}
                or sum(item.file_size for item in items) > 2_001_000
            ):
                raise PatchCoreError("PatchCore bank archive members are invalid.")
        archive_file.seek(0)
        with np.load(archive_file, allow_pickle=False) as bank:
            features = bank["features"]
            rows = bank["rows"]
    except (BadZipFile, EOFError, OSError, ValueError) as exc:
        raise PatchCoreError("PatchCore bank could not be decoded.") from exc
    patch_count = len(fit.inputs) * PATCH_COUNT
    expected = min(CORESET_CAP, patch_count)
    if (
        features.shape != (expected, FEATURE_DIMENSION)
        or features.dtype != np.float32
        or not np.isfinite(features).all()
        or rows.shape != (expected,)
        or rows.dtype != np.int64
        or rows[0] != 0
        or np.unique(rows).size != expected
        or np.any(rows < 0)
        or np.any(rows >= patch_count)
    ):
        raise PatchCoreError("PatchCore bank shape, values, or provenance are invalid.")
    return fit, features


def validate_calibration_inputs(
    validation: Validation, fit: Fit, fit_sha256: str
) -> None:
    validate_basis(validation.basis)
    validate_inputs([row.sample for row in validation.scores], "validation")
    disjoint_bytes(fit.inputs, [row.sample for row in validation.scores])
    if validation.basis != fit.basis or validation.fit_sha256 != fit_sha256:
        raise PatchCoreError("PatchCore validation scores do not match the input bank.")


def calibrate(validation: Validation) -> Calibration:
    selection = NormalValidationQuantileThresholdSelector().select(
        validation_scores=[row.score for row in validation.scores],
        validation_labels=[row.sample.label for row in validation.scores],
        split_metadata=[row.sample.split for row in validation.scores],
        quantile=DEFAULT_QUANTILE,
    )
    return Calibration.model_validate(asdict(selection))


def candidate_id(record: Candidate) -> str:
    return sha256_bytes(
        canonical_json(
            record.model_dump(mode="json", exclude={"candidate_id", "frozen_at_utc"})
        )
    )


def load_candidate(
    root: Path,
    *,
    expected_manifest_sha256: str | None = None,
    retain_checkpoint: bool = False,
) -> LoadedCandidate:
    record = read_record(
        member(root, CANDIDATE_FILE), Candidate, expected_manifest_sha256
    )
    validate_basis(record.basis)
    if (
        record.candidate_id != candidate_id(record)
        or record.members.keys() != CANDIDATE_MEMBERS
        or record.members[WEIGHTS_FILE] != WEIGHTS_SHA256
    ):
        raise PatchCoreError("PatchCore candidate identity or members are invalid.")
    weights = member(root, WEIGHTS_FILE)
    checkpoint = None
    if retain_checkpoint:
        with weights.open("rb") as handle:
            checkpoint = handle.read(50_000_001)
        if len(checkpoint) > 50_000_000:
            raise PatchCoreError("PatchCore checkpoint exceeds the supported size.")
        checkpoint_digest = sha256_bytes(checkpoint)
    else:
        checkpoint_digest = sha256_file(weights)
    if checkpoint_digest != record.members[WEIGHTS_FILE]:
        raise PatchCoreError("PatchCore candidate checkpoint checksum does not match.")
    fit, features = load_fit(
        root,
        expected_metadata=record.members[FIT_FILE],
        expected_bank=record.members[BANK_FILE],
    )
    validation = read_record(
        member(root, VALIDATION_FILE), Validation, record.members[VALIDATION_FILE]
    )
    validate_calibration_inputs(validation, fit, record.members[FIT_FILE])
    if fit.basis != record.basis or calibrate(validation) != record.calibration:
        raise PatchCoreError(
            "PatchCore candidate lineage or calibrated threshold is invalid."
        )
    return LoadedCandidate(record, fit, validation, features, checkpoint)
