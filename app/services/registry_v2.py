"""Maintenance-locked v2 registry mutations and audited approval actions."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.contracts.model_registry import ModelCandidateV2, ModelStage, PromotionCriteria
from app.models.prediction import Prediction, PredictionStatus
from app.models.prediction_admission import PredictionAdmissionControl
from app.services.anomaly_inference_service import AnomalyInferenceService
from app.services.model_registry import ModelRegistryError, PromotionRejectedError
from app.services.promoted_model_resolver import (
    PromotedModelResolver,
    PromotedModelSelection,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _validation_metric(name: str) -> bool:
    """Only explicitly named validation evidence may gate promotion."""
    return name.startswith("validation_") and "test" not in re.split(
        r"[^a-z0-9]+", name.lower()
    )


def _load_fresh_service(selection, *, repository_root: Path):
    """Revalidate package members even if a worker cached an older load."""
    if selection.candidate.model_family == "resnet18_knn":
        from app.services.model_package_loader import load_promoted_model_package

        baseline = PromotedModelSelection.from_candidate(
            selection.candidate, repository_root=repository_root
        )
        return AnomalyInferenceService(package=load_promoted_model_package(baseline))
    if selection.candidate.model_family == "patchcore":
        from app.services.patchcore_inference_service import PatchCoreInferenceService

        return PatchCoreInferenceService(selection, repository_root=repository_root)
    raise ModelRegistryError("Unsupported model family.")


def validate_registry_state(connection: sqlite3.Connection) -> None:
    """Validate all v2 pointers and audit links inside the write transaction."""
    defaults = connection.execute(
        "SELECT environment, active_version, rollback_version FROM registry_defaults"
    ).fetchall()
    if {row["environment"] for row in defaults} != {"staging", "production"}:
        raise ModelRegistryError("Registry environments are incomplete.")
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ModelRegistryError("Registry references are inconsistent.")
    for state in defaults:
        rows = connection.execute(
            "SELECT a.slot, a.model_version, c.package_id, m.metadata_json, p.outcome, "
            "p.environment AS attempt_environment, p.requested_version "
            "FROM registry_approved_versions a "
            "LEFT JOIN model_candidates c ON c.model_version=a.model_version "
            "LEFT JOIN registry_candidate_metadata_v2 m ON m.model_version=a.model_version "
            "LEFT JOIN promotion_attempts p ON p.attempt_id=a.approval_attempt_id "
            "WHERE a.environment=?",
            (state["environment"],),
        ).fetchall()
        versions = {row["model_version"] for row in rows}
        if len(rows) > 2 or len(versions) != len(rows):
            raise ModelRegistryError("Registry approved slots are inconsistent.")
        if any(
            state[field] is not None and state[field] not in versions
            for field in ("active_version", "rollback_version")
        ):
            raise ModelRegistryError(
                "Registry default or rollback target is not approved."
            )
        for row in rows:
            try:
                candidate = ModelCandidateV2.model_validate_json(row["metadata_json"])
            except (TypeError, ValueError) as exc:
                raise ModelRegistryError(
                    "Approved candidate metadata is invalid."
                ) from exc
            if (
                row["slot"] not in (1, 2)
                or row["outcome"] != "approved"
                or row["attempt_environment"] != state["environment"]
                or row["requested_version"] != row["model_version"]
                or candidate.model_version != row["model_version"]
                or candidate.package_id != row["package_id"]
            ):
                raise ModelRegistryError("Registry approval audit is inconsistent.")


class RegistryV2:
    """Operations hold the PostgreSQL pause row while mutating SQLite."""

    def __init__(self, path: Path, *, repository_root: Path) -> None:
        self.path = path.resolve()
        self.root = repository_root.resolve()

    def _lock_pause(self, db: Session) -> None:
        row = db.scalar(
            select(PredictionAdmissionControl)
            .where(PredictionAdmissionControl.id == 1)
            .with_for_update()
        )
        if row is None or not row.maintenance_paused:
            raise ModelRegistryError("Registry changes require paused admission.")

    def _connect(self) -> sqlite3.Connection:
        if not self.path.is_file():
            raise ModelRegistryError("Registry is unavailable.")
        connection = sqlite3.connect(
            f"{self.path.as_uri()}?mode=rw", uri=True, timeout=1
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")
        metadata = connection.execute(
            "SELECT schema_version FROM registry_metadata WHERE singleton = 1"
        ).fetchone()
        if metadata is None or metadata["schema_version"] != "vddai.model_registry.v2":
            connection.close()
            raise ModelRegistryError("Registry schema is incompatible.")
        return connection

    @contextmanager
    def _mutation(self):
        connection = self._connect()
        try:
            validate_registry_state(connection)
            yield connection
            validate_registry_state(connection)
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def register(self, db: Session, candidate: ModelCandidateV2) -> None:
        self._lock_pause(db)
        # Verify immutable package bytes before registration; the trusted adapter
        # performs full family-specific validation during approval.
        manifest = (self.root / candidate.package_manifest_path).resolve()
        try:
            manifest.relative_to(self.root)
            from app.services.model_registry import _sha256_file

            if _sha256_file(manifest) != candidate.package_manifest_sha256:
                raise ModelRegistryError("Candidate manifest checksum is invalid.")
            with self._mutation() as connection:
                connection.execute(
                    "INSERT INTO model_candidates (model_version, package_id, metadata_json, registered_at) VALUES (?, ?, ?, ?)",
                    (
                        candidate.model_version,
                        candidate.package_id,
                        candidate.model_dump_json(),
                        candidate.registered_at.isoformat(),
                    ),
                )
                connection.execute(
                    "INSERT INTO registry_candidate_metadata_v2 VALUES (?, ?)",
                    (candidate.model_version, candidate.model_dump_json()),
                )
        except (ValueError, sqlite3.Error, OSError) as exc:
            raise ModelRegistryError("Candidate registration failed.") from exc

    def approve(
        self,
        db: Session,
        *,
        environment: ModelStage,
        model_version: str,
        actor: str,
        reason: str,
        criteria: PromotionCriteria,
        smoke_image: bytes,
    ) -> str:
        self._lock_pause(db)
        if (
            environment not in (ModelStage.STAGING, ModelStage.PRODUCTION)
            or not actor.strip()
            or not reason.strip()
        ):
            raise ModelRegistryError(
                "Approval environment, actor and reason are required."
            )
        attempt_id = str(uuid4())
        rejection: list[str] = []
        with self._mutation() as connection:
            row = connection.execute(
                "SELECT metadata_json FROM registry_candidate_metadata_v2 WHERE model_version = ?",
                (model_version,),
            ).fetchone()
            if row is None:
                raise ModelRegistryError("Candidate does not exist.")
            candidate = ModelCandidateV2.model_validate_json(row["metadata_json"])
            current = connection.execute(
                "SELECT active_version FROM registry_defaults WHERE environment = ?",
                (environment.value,),
            ).fetchone()
            if current is None:
                raise ModelRegistryError("Registry environment is missing.")
            slots = connection.execute(
                "SELECT slot, model_version FROM registry_approved_versions WHERE environment = ?",
                (environment.value,),
            ).fetchall()
            available = next(
                (slot for slot in (1, 2) if slot not in {row["slot"] for row in slots}),
                None,
            )
            if available is None or any(
                row["model_version"] == model_version for row in slots
            ):
                rejection.append("Requested candidate cannot occupy an available slot.")
            if (
                environment == ModelStage.PRODUCTION
                and not connection.execute(
                    "SELECT 1 FROM registry_approved_versions WHERE environment = 'staging' AND model_version = ?",
                    (model_version,),
                ).fetchone()
            ):
                rejection.append("Production approval requires staging approval.")
            for name, minimum in criteria.minimum_metrics.items():
                observed = candidate.metrics.values.get(name)
                if (
                    not _validation_metric(name)
                    or observed is None
                    or observed < minimum
                ):
                    rejection.append("A required validation metric did not pass.")
            try:
                resolver = PromotedModelResolver(self.path, repository_root=self.root)
                selection = resolver.resolve_pinned(
                    candidate.model_version,
                    candidate.package_id,
                    candidate.package_manifest_sha256,
                )
                result = _load_fresh_service(
                    selection, repository_root=self.root
                ).predict(smoke_image)
                if result.model_version != candidate.package_id:
                    raise ModelRegistryError(
                        "Smoke inference selected the wrong package."
                    )
                if (
                    result.model_lineage.manifest_fingerprint
                    != candidate.manifest_fingerprint
                ):
                    raise ModelRegistryError("Smoke lineage does not match candidate.")
            except Exception as exc:
                rejection.append(
                    f"Package validation or smoke inference failed: {type(exc).__name__}."
                )
            decided = _now()
            connection.execute(
                "INSERT INTO promotion_attempts (attempt_id, action, environment, requested_version, previous_version, outcome, requested_by, reason, requested_at, decided_at, criteria_json, checks_json, rejection_reasons_json) VALUES (?, 'promote', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    attempt_id,
                    environment.value,
                    model_version,
                    current["active_version"],
                    "rejected" if rejection else "approved",
                    actor,
                    reason,
                    decided,
                    decided,
                    criteria.model_dump_json(),
                    json.dumps({"operation": "approve_slot", "slot": available}),
                    json.dumps(rejection) if rejection else None,
                ),
            )
            if not rejection:
                connection.execute(
                    "INSERT INTO registry_approved_versions VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        environment.value,
                        available,
                        model_version,
                        decided,
                        actor,
                        attempt_id,
                    ),
                )
        if rejection:
            raise PromotionRejectedError(attempt_id, rejection)
        return attempt_id

    def set_default(
        self,
        db: Session,
        *,
        environment: ModelStage,
        model_version: str,
        actor: str,
        reason: str,
        criteria: PromotionCriteria,
        smoke_image: bytes,
        rollback: bool = False,
    ) -> str:
        self._lock_pause(db)
        if (
            environment not in (ModelStage.STAGING, ModelStage.PRODUCTION)
            or not actor.strip()
            or not reason.strip()
        ):
            raise ModelRegistryError(
                "Transition environment, actor and reason are required."
            )
        attempt_id = str(uuid4())
        rejection: list[str] = []
        with self._mutation() as connection:
            state = connection.execute(
                "SELECT active_version, rollback_version FROM registry_defaults WHERE environment = ?",
                (environment.value,),
            ).fetchone()
            row = connection.execute(
                "SELECT m.metadata_json FROM registry_approved_versions a JOIN registry_candidate_metadata_v2 m ON a.model_version=m.model_version WHERE a.environment = ? AND a.model_version = ?",
                (environment.value, model_version),
            ).fetchone()
            if state is None or row is None:
                raise ModelRegistryError("Default candidate is not approved.")
            candidate = ModelCandidateV2.model_validate_json(row["metadata_json"])
            if rollback and state["rollback_version"] != model_version:
                rejection.append("Requested model is not the recorded rollback target.")
            if state["active_version"] == model_version:
                rejection.append("Requested candidate is already the default.")
            for name, minimum in criteria.minimum_metrics.items():
                value = candidate.metrics.values.get(name)
                if not _validation_metric(name) or value is None or value < minimum:
                    rejection.append("A required validation metric did not pass.")
            try:
                resolver = PromotedModelResolver(self.path, repository_root=self.root)
                resolver.resolve_approved_candidate(
                    environment, candidate.model_version
                )
                selection = resolver.resolve_pinned(
                    candidate.model_version,
                    candidate.package_id,
                    candidate.package_manifest_sha256,
                )
                result = _load_fresh_service(
                    selection, repository_root=self.root
                ).predict(smoke_image)
                if (
                    result.model_version != candidate.package_id
                    or result.model_lineage.manifest_fingerprint
                    != candidate.manifest_fingerprint
                ):
                    raise ModelRegistryError("Smoke lineage does not match candidate.")
            except Exception as exc:
                rejection.append(
                    f"Package validation or smoke inference failed: {type(exc).__name__}."
                )
            decided = _now()
            connection.execute(
                "INSERT INTO promotion_attempts (attempt_id, action, environment, requested_version, previous_version, outcome, requested_by, reason, requested_at, decided_at, criteria_json, checks_json, rejection_reasons_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    attempt_id,
                    "rollback" if rollback else "promote",
                    environment.value,
                    model_version,
                    state["active_version"],
                    "rejected" if rejection else "approved",
                    actor,
                    reason,
                    decided,
                    decided,
                    criteria.model_dump_json(),
                    json.dumps(
                        {"operation": "rollback" if rollback else "set_default"}
                    ),
                    json.dumps(rejection) if rejection else None,
                ),
            )
            if not rejection:
                connection.execute(
                    "UPDATE registry_defaults SET active_version = ?, rollback_version = ?, updated_at = ?, updated_by = ?, reason = ? WHERE environment = ?",
                    (
                        model_version,
                        state["active_version"],
                        decided,
                        actor,
                        reason,
                        environment.value,
                    ),
                )
        if rejection:
            raise PromotionRejectedError(attempt_id, rejection)
        return attempt_id

    def retire_rollback(
        self,
        db: Session,
        *,
        environment: ModelStage,
        model_version: str,
        actor: str,
        reason: str,
    ) -> None:
        self._lock_pause(db)
        if (
            environment not in (ModelStage.STAGING, ModelStage.PRODUCTION)
            or not actor.strip()
            or not reason.strip()
        ):
            raise ModelRegistryError(
                "Retirement environment, actor and reason are required."
            )
        if db.scalar(
            select(Prediction.id)
            .where(
                Prediction.status.in_(
                    (PredictionStatus.QUEUED.value, PredictionStatus.PROCESSING.value)
                ),
                Prediction.selected_model_version == model_version,
            )
            .limit(1)
        ):
            raise ModelRegistryError("Outstanding jobs retain the rollback target.")
        with self._mutation() as connection:
            state = connection.execute(
                "SELECT active_version, rollback_version FROM registry_defaults WHERE environment = ?",
                (environment.value,),
            ).fetchone()
            if state is None or state["rollback_version"] != model_version:
                raise ModelRegistryError(
                    "Recorded rollback target does not match the expected version."
                )
            decided = _now()
            changed = connection.execute(
                "UPDATE registry_defaults SET rollback_version = NULL, updated_at = ?, updated_by = ?, reason = ? "
                "WHERE environment = ? AND rollback_version = ?",
                (decided, actor, reason, environment.value, model_version),
            ).rowcount
            if changed != 1:
                raise ModelRegistryError("Rollback target changed during retirement.")
            connection.execute(
                "INSERT INTO registry_maintenance_events VALUES (?, ?, 'retire_rollback', ?, ?, ?, ?, ?, '{}')",
                (
                    str(uuid4()),
                    environment.value,
                    model_version,
                    state["active_version"],
                    actor,
                    reason,
                    decided,
                ),
            )

    def remove(
        self,
        db: Session,
        *,
        environment: ModelStage,
        model_version: str,
        actor: str,
        reason: str,
    ) -> None:
        self._lock_pause(db)
        if (
            environment not in (ModelStage.STAGING, ModelStage.PRODUCTION)
            or not actor.strip()
            or not reason.strip()
        ):
            raise ModelRegistryError(
                "Removal environment, actor and reason are required."
            )
        if db.scalar(
            select(Prediction.id)
            .where(
                Prediction.status.in_(
                    (PredictionStatus.QUEUED.value, PredictionStatus.PROCESSING.value)
                ),
                Prediction.selected_model_version == model_version,
            )
            .limit(1)
        ):
            raise ModelRegistryError("Outstanding jobs retain this candidate.")
        with self._mutation() as connection:
            state = connection.execute(
                "SELECT active_version, rollback_version FROM registry_defaults WHERE environment = ?",
                (environment.value,),
            ).fetchone()
            if state is None or model_version in (
                state["active_version"],
                state["rollback_version"],
            ):
                raise ModelRegistryError(
                    "Default and rollback candidates cannot be removed."
                )
            if (
                connection.execute(
                    "DELETE FROM registry_approved_versions WHERE environment = ? AND model_version = ?",
                    (environment.value, model_version),
                ).rowcount
                != 1
            ):
                raise ModelRegistryError("Approved candidate does not exist.")
            decided = _now()
            connection.execute(
                "INSERT INTO registry_maintenance_events VALUES (?, ?, 'remove_slot', ?, ?, ?, ?, ?, '{}')",
                (
                    str(uuid4()),
                    environment.value,
                    model_version,
                    state["active_version"],
                    actor,
                    reason,
                    decided,
                ),
            )
