"""Read-only resolution of approved serving candidates."""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from app.contracts.model_registry import (
    MODEL_REGISTRY_SCHEMA_VERSION,
    ModelCandidate,
    ModelCandidateV2,
    ModelStage,
)
from app.services.model_package_loader import ProductionModelPackage


class PromotedModelResolutionError(RuntimeError):
    """Production registry state cannot safely select one model package."""


class UnapprovedModelVersionError(PromotedModelResolutionError):
    """The requested version is not in the environment's approved set."""


@dataclass(frozen=True, slots=True)
class PinnedModelSelection:
    """Immutable registry candidate identity fixed at job admission."""

    model_version: str
    package_id: str
    package_manifest_sha256: str
    candidate: ModelCandidateV2


@dataclass(frozen=True, slots=True)
class PromotedModelSelection:
    """Immutable internal selection used as the runtime cache key."""

    model_version: str
    package_id: str
    package_manifest_path: Path
    package_manifest_sha256: str
    feature_bank_dir: Path
    feature_bank_sha256: str
    dataset_name: str
    dataset_category: str
    dataset_version: str
    manifest_fingerprint: str

    @classmethod
    def from_candidate(
        cls,
        candidate: ModelCandidate,
        *,
        repository_root: Path,
    ) -> PromotedModelSelection:
        resolved_root = repository_root.resolve()
        manifest_path = (resolved_root / candidate.package_manifest_path).resolve()
        feature_bank_dir = (resolved_root / candidate.feature_bank_dir).resolve()
        for path, name in (
            (manifest_path, "Package manifest"),
            (feature_bank_dir, "Feature-bank directory"),
        ):
            try:
                path.relative_to(resolved_root)
            except ValueError as exc:
                raise PromotedModelResolutionError(
                    f"{name} escapes the configured artifact root."
                ) from exc
        if not manifest_path.is_file():
            raise PromotedModelResolutionError(
                "Promoted package manifest is missing or unreadable."
            )
        if not feature_bank_dir.is_dir():
            raise PromotedModelResolutionError(
                "Promoted feature-bank directory is missing or unreadable."
            )
        if _sha256_file(manifest_path) != candidate.package_manifest_sha256:
            raise PromotedModelResolutionError(
                "Promoted package-manifest checksum does not match the registry."
            )
        return cls(
            model_version=candidate.model_version,
            package_id=candidate.package_id,
            package_manifest_path=manifest_path,
            package_manifest_sha256=candidate.package_manifest_sha256,
            feature_bank_dir=feature_bank_dir,
            feature_bank_sha256=candidate.feature_bank_sha256,
            dataset_name=candidate.dataset_name,
            dataset_category=candidate.dataset_category,
            dataset_version=candidate.dataset_version,
            manifest_fingerprint=candidate.manifest_fingerprint,
        )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as artifact_file:
            for chunk in iter(lambda: artifact_file.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise PromotedModelResolutionError(
            "Promoted package manifest is missing or unreadable."
        ) from exc
    return f"sha256:{digest.hexdigest()}"


class PromotedModelResolver:
    """Resolve production state without creating or mutating registry data."""

    def __init__(self, registry_path: Path, *, repository_root: Path) -> None:
        self.registry_path = registry_path.resolve()
        self.repository_root = repository_root.resolve()

    def resolve_pinned(
        self, model_version: str, package_id: str, package_manifest_sha256: str
    ) -> PinnedModelSelection:
        """Resolve an immutable candidate, including one retired after admission."""
        if not self.registry_path.is_file():
            raise PromotedModelResolutionError("Model registry is unavailable.")
        try:
            connection = sqlite3.connect(
                f"{self.registry_path.as_uri()}?mode=ro", uri=True, timeout=1.0
            )
            connection.row_factory = sqlite3.Row
            with connection:
                connection.execute("BEGIN")
                metadata = connection.execute(
                    "SELECT schema_version FROM registry_metadata WHERE singleton = 1"
                ).fetchone()
                row = connection.execute(
                    "SELECT c.package_id, m.metadata_json FROM model_candidates c "
                    "JOIN registry_candidate_metadata_v2 m ON m.model_version = c.model_version "
                    "WHERE c.model_version = ?",
                    (model_version,),
                ).fetchone()
                if (
                    metadata is None
                    or metadata["schema_version"] != "vddai.model_registry.v2"
                    or row is None
                ):
                    raise PromotedModelResolutionError(
                        "Pinned candidate is unavailable."
                    )
                candidate = ModelCandidateV2.model_validate_json(row["metadata_json"])
                if (
                    candidate.model_version != model_version
                    or candidate.package_id != package_id
                    or row["package_id"] != package_id
                    or candidate.package_manifest_sha256 != package_manifest_sha256
                ):
                    raise PromotedModelResolutionError(
                        "Pinned candidate identity is inconsistent."
                    )
                path = (
                    self.repository_root / candidate.package_manifest_path
                ).resolve()
                try:
                    path.relative_to(self.repository_root)
                except ValueError as exc:
                    raise PromotedModelResolutionError(
                        "Pinned manifest escapes artifact root."
                    ) from exc
                if _sha256_file(path) != package_manifest_sha256:
                    raise PromotedModelResolutionError(
                        "Pinned manifest checksum is invalid."
                    )
                return PinnedModelSelection(
                    model_version, package_id, package_manifest_sha256, candidate
                )
        except (sqlite3.Error, ValidationError, OSError) as exc:
            raise PromotedModelResolutionError(
                "Pinned registry selection is unreadable."
            ) from exc
        finally:
            if "connection" in locals():
                connection.close()

    def resolve_for_admission(
        self, environment: ModelStage, requested_version: str | None = None
    ) -> PinnedModelSelection:
        """Select from one validated v2 snapshot without exposing registry details."""
        with self._approved_snapshot(environment) as (connection, default, versions):
            if default is None:
                raise PromotedModelResolutionError("Environment has no default model.")
            selected = requested_version if requested_version is not None else default
            return self._pin_approved_candidate(connection, versions, selected)

    def resolve_approved_candidate(
        self, environment: ModelStage, model_version: str
    ) -> PinnedModelSelection:
        """Validate an explicit approval for registry maintenance, including bootstrap."""
        with self._approved_snapshot(environment) as (connection, _, versions):
            return self._pin_approved_candidate(connection, versions, model_version)

    def _pin_approved_candidate(
        self, connection: sqlite3.Connection, versions: list[str], model_version: str
    ) -> PinnedModelSelection:
        if model_version not in versions:
            raise UnapprovedModelVersionError("Requested model is unavailable.")
        candidate = self._read_approved_candidate(connection, model_version)
        return PinnedModelSelection(
            candidate.model_version,
            candidate.package_id,
            candidate.package_manifest_sha256,
            candidate,
        )

    def list_approved_models(
        self, environment: ModelStage
    ) -> tuple[str | None, list[ModelCandidateV2]]:
        """Read the default and approved candidate metadata in registry slot order."""
        with self._approved_snapshot(environment) as (connection, default, versions):
            return default, [
                self._read_approved_candidate(connection, version)
                for version in versions
            ]

    @contextmanager
    def _approved_snapshot(
        self, environment: ModelStage
    ) -> Iterator[tuple[sqlite3.Connection, str | None, list[str]]]:
        if environment not in (ModelStage.STAGING, ModelStage.PRODUCTION):
            raise PromotedModelResolutionError("Invalid registry environment.")
        if not self.registry_path.is_file():
            raise PromotedModelResolutionError("Model registry is unavailable.")
        try:
            with closing(
                sqlite3.connect(
                    f"{self.registry_path.as_uri()}?mode=ro", uri=True, timeout=1.0
                )
            ) as connection, connection:
                connection.row_factory = sqlite3.Row
                connection.execute("BEGIN")
                metadata = connection.execute(
                    "SELECT schema_version FROM registry_metadata WHERE singleton = 1"
                ).fetchone()
                default = connection.execute(
                    "SELECT active_version, rollback_version FROM registry_defaults "
                    "WHERE environment = ?",
                    (environment.value,),
                ).fetchone()
                approved = connection.execute(
                    "SELECT a.slot, a.model_version, p.outcome, p.environment AS attempt_environment, "
                    "p.requested_version FROM registry_approved_versions a "
                    "LEFT JOIN promotion_attempts p ON p.attempt_id = a.approval_attempt_id "
                    "WHERE a.environment = ? ORDER BY a.slot",
                    (environment.value,),
                ).fetchall()
                if (
                    metadata is None
                    or metadata["schema_version"] != "vddai.model_registry.v2"
                    or default is None
                ):
                    raise PromotedModelResolutionError(
                        "Registry schema or defaults are incompatible."
                    )
                versions = [row["model_version"] for row in approved]
                if (
                    len(versions) > 2
                    or len(set(versions)) != len(versions)
                    or any(
                        row["slot"] not in (1, 2)
                        or row["outcome"] != "approved"
                        or row["attempt_environment"] != environment.value
                        or row["requested_version"] != row["model_version"]
                        for row in approved
                    )
                    or (
                        default["active_version"] is not None
                        and default["active_version"] not in versions
                    )
                    or (
                        default["rollback_version"] is not None
                        and default["rollback_version"] not in versions
                    )
                ):
                    raise PromotedModelResolutionError(
                        "Registry approval state is inconsistent."
                    )
                yield connection, default["active_version"], versions
        except (sqlite3.Error, ValidationError, OSError) as exc:
            raise PromotedModelResolutionError(
                "Model registry is unreadable or incompatible."
            ) from exc

    @staticmethod
    def _read_approved_candidate(
        connection: sqlite3.Connection, version: str
    ) -> ModelCandidateV2:
        row = connection.execute(
            "SELECT c.package_id, m.metadata_json FROM model_candidates c "
            "JOIN registry_candidate_metadata_v2 m ON m.model_version = c.model_version "
            "WHERE c.model_version = ?",
            (version,),
        ).fetchone()
        if row is None:
            raise PromotedModelResolutionError("Approved candidate is missing.")
        candidate = ModelCandidateV2.model_validate_json(row["metadata_json"])
        if (
            candidate.model_version != version
            or candidate.package_id != row["package_id"]
        ):
            raise PromotedModelResolutionError(
                "Approved candidate identity is inconsistent."
            )
        return candidate

    def resolve(self) -> PromotedModelSelection:
        if not self.registry_path.is_file():
            raise PromotedModelResolutionError(
                "Model registry is missing or unreadable."
            )
        try:
            connection = sqlite3.connect(
                f"{self.registry_path.as_uri()}?mode=ro",
                uri=True,
            )
            connection.row_factory = sqlite3.Row
            with connection:
                metadata = connection.execute(
                    "SELECT schema_version FROM registry_metadata WHERE singleton = 1"
                ).fetchone()
                state = connection.execute(
                    "SELECT active_version FROM registry_environments "
                    "WHERE environment = ?",
                    (ModelStage.PRODUCTION.value,),
                ).fetchone()
                if metadata is None or metadata["schema_version"] != (
                    MODEL_REGISTRY_SCHEMA_VERSION
                ):
                    raise PromotedModelResolutionError(
                        "Model registry schema is missing or incompatible."
                    )
                if state is None or not state["active_version"]:
                    raise PromotedModelResolutionError(
                        "No production model version is promoted."
                    )
                candidate_row = connection.execute(
                    "SELECT metadata_json FROM model_candidates "
                    "WHERE model_version = ?",
                    (state["active_version"],),
                ).fetchone()
        except PromotedModelResolutionError:
            raise
        except sqlite3.Error as exc:
            raise PromotedModelResolutionError(
                "Model registry is unreadable or incompatible."
            ) from exc
        finally:
            if "connection" in locals():
                connection.close()

        if candidate_row is None:
            raise PromotedModelResolutionError(
                "Promoted production model has no candidate record."
            )
        try:
            candidate = ModelCandidate.model_validate_json(
                candidate_row["metadata_json"]
            )
        except ValidationError as exc:
            raise PromotedModelResolutionError(
                "Promoted candidate metadata is invalid."
            ) from exc
        if candidate.model_version != state["active_version"]:
            raise PromotedModelResolutionError(
                "Promoted candidate identity is inconsistent."
            )
        return PromotedModelSelection.from_candidate(
            candidate,
            repository_root=self.repository_root,
        )


def validate_selected_package(
    selection: PromotedModelSelection,
    package: ProductionModelPackage,
) -> None:
    """Ensure loader output still matches immutable registry lineage."""
    lineage = package.lineage
    if any(
        (
            package.package_id != selection.package_id,
            lineage.dataset_name != selection.dataset_name,
            lineage.dataset_category != selection.dataset_category,
            lineage.dataset_version != selection.dataset_version,
            lineage.manifest_fingerprint != selection.manifest_fingerprint,
            lineage.feature_bank_sha256 != selection.feature_bank_sha256,
        )
    ):
        raise PromotedModelResolutionError(
            "Loaded package lineage does not match promoted registry metadata."
        )
