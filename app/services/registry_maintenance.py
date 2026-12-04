"""Admission pause and verified resume for operator-driven registry work."""

from datetime import UTC, datetime
from pathlib import Path
import re
import sqlite3

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.contracts.model_registry import ModelStage
from app.models.prediction_admission import PredictionAdmissionControl
from app.services.model_registry import ModelRegistryError
from app.services.promoted_model_resolver import (
    PromotedModelResolver,
    PromotedModelSelection,
    UnapprovedModelVersionError,
)


def pause_admission(db: Session, *, reason: str) -> None:
    if not re.fullmatch(r"[a-z0-9_]{1,64}", reason):
        raise ModelRegistryError("A bounded maintenance reason code is required.")
    control = db.scalar(
        select(PredictionAdmissionControl)
        .where(PredictionAdmissionControl.id == 1)
        .with_for_update()
    )
    if control is None or control.maintenance_paused:
        raise ModelRegistryError("Admission control is missing or already paused.")
    control.maintenance_paused = True
    control.maintenance_reason = reason
    control.maintenance_paused_at = datetime.now(UTC).replace(tzinfo=None)
    db.commit()


def resume_admission(
    db: Session, *, registry_path: Path, repository_root: Path
) -> None:
    control = db.scalar(
        select(PredictionAdmissionControl)
        .where(PredictionAdmissionControl.id == 1)
        .with_for_update()
    )
    if control is None or not control.maintenance_paused:
        raise ModelRegistryError("Admission control is missing or not paused.")
    registry_path = registry_path.resolve()
    if not registry_path.is_file():
        raise ModelRegistryError("Registry is unavailable.")
    resolver = PromotedModelResolver(registry_path, repository_root=repository_root)
    try:
        connection = sqlite3.connect(
            f"{registry_path.as_uri()}?mode=ro", uri=True, timeout=1
        )
        connection.row_factory = sqlite3.Row
        with connection:
            connection.execute("BEGIN")
            if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ModelRegistryError("Registry integrity check failed.")
            versions = connection.execute(
                "SELECT environment, model_version FROM registry_approved_versions"
            ).fetchall()
            for environment in (ModelStage.STAGING, ModelStage.PRODUCTION):
                selected = [
                    row["model_version"]
                    for row in versions
                    if row["environment"] == environment.value
                ]
                if not selected:
                    try:
                        resolver.resolve_approved_candidate(
                            environment, "unapproved-probe"
                        )
                    except UnapprovedModelVersionError:
                        pass
                for version in selected:
                    approved_selection = resolver.resolve_approved_candidate(
                        environment, version
                    )
                    pinned = resolver.resolve_pinned(
                        approved_selection.model_version,
                        approved_selection.package_id,
                        approved_selection.package_manifest_sha256,
                    )
                    if pinned.candidate.model_family == "resnet18_knn":
                        from app.services.model_package_loader import (
                            load_promoted_model_package,
                        )

                        selection = PromotedModelSelection.from_candidate(
                            pinned.candidate, repository_root=repository_root
                        )
                        load_promoted_model_package(selection)
                    else:
                        from app.services.patchcore_inference_service import (
                            PatchCoreInferenceService,
                        )

                        PatchCoreInferenceService(
                            pinned, repository_root=repository_root.resolve()
                        )
    except sqlite3.Error as exc:
        raise ModelRegistryError("Registry validation failed.") from exc
    finally:
        if "connection" in locals():
            connection.close()
    control.maintenance_paused = False
    control.maintenance_reason = None
    control.maintenance_paused_at = None
    db.commit()
