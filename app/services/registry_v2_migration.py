"""Explicit, fail-closed migration of a paused v1 model registry."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.contracts.model_registry import ModelCandidate, ModelCandidateV2
from app.models.prediction_admission import PredictionAdmissionControl
from app.models.prediction import Prediction, PredictionStatus
from app.services.model_package_loader import ProductionModelPackage
from app.services.model_registry import ModelRegistry, ModelRegistryError
from app.services.promoted_model_resolver import PromotedModelSelection


def migrate_registry_v2(
    db: Session,
    *,
    registry_path: Path,
    backup_path: Path,
    repository_root: Path,
    actor: str,
    package_validator: Callable[[ModelCandidate], ProductionModelPackage],
) -> None:
    """Migrate a registry while holding its already committed admission pause.

    The caller owns the PostgreSQL transaction. Holding the control-row lock
    prevents another maintenance operation from resuming admission mid-migration.
    A failure leaves the previously committed pause in place.
    """
    if not actor.strip():
        raise ModelRegistryError("A migration actor is required.")
    control = db.scalar(
        select(PredictionAdmissionControl)
        .where(PredictionAdmissionControl.id == 1)
        .with_for_update()
    )
    if control is None or not control.maintenance_paused:
        raise ModelRegistryError("Registry migration requires paused admission.")
    source_path = registry_path.resolve()
    target_path = backup_path.resolve()
    if source_path == target_path or not source_path.is_file():
        raise ModelRegistryError("Registry or backup path is invalid.")
    # Exclusive creation prevents overwriting an existing operator backup.
    with target_path.open("xb"):
        pass
    connection = sqlite3.connect(f"{source_path.as_uri()}?mode=rw", uri=True, timeout=1)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        before_backup = connection.execute("PRAGMA data_version").fetchone()[0]
        with sqlite3.connect(target_path) as backup:
            connection.backup(backup)
            if backup.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ModelRegistryError("Registry backup integrity check failed.")
        connection.execute("BEGIN IMMEDIATE")
        if connection.execute("PRAGMA data_version").fetchone()[0] != before_backup:
            raise ModelRegistryError("Registry changed while its backup was taken.")
        metadata = connection.execute(
            "SELECT schema_version FROM registry_metadata WHERE singleton = 1"
        ).fetchone()
        if metadata is None or metadata["schema_version"] != "vddai.model_registry.v1":
            raise ModelRegistryError("Registry is not a supported v1 registry.")
        candidates: list[ModelCandidateV2] = []
        for row in connection.execute(
            "SELECT model_version, package_id, metadata_json FROM model_candidates"
        ):
            candidate = ModelCandidate.model_validate_json(row["metadata_json"])
            if (
                candidate.model_version != row["model_version"]
                or candidate.package_id != row["package_id"]
            ):
                raise ModelRegistryError("Existing candidate identity is inconsistent.")
            PromotedModelSelection.from_candidate(
                candidate, repository_root=repository_root
            )
            package = package_validator(candidate)
            ModelRegistry._validate_loaded_package(candidate, package)
            candidates.append(
                ModelCandidateV2.model_validate(
                    {
                        **candidate.model_dump(),
                        "schema_version": "vddai.model_registry.v2",
                        "model_family": "resnet18_knn",
                    }
                )
            )
        for statement in _SCHEMA:
            connection.execute(statement)
        for candidate in candidates:
            connection.execute(
                "INSERT INTO registry_candidate_metadata_v2 (model_version, metadata_json) VALUES (?, ?)",
                (candidate.model_version, candidate.model_dump_json()),
            )
        states = connection.execute("SELECT * FROM registry_environments").fetchall()
        if {row["environment"] for row in states} != {"staging", "production"}:
            raise ModelRegistryError("Registry environments are incomplete.")
        migrated_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        production_active = next(
            row["active_version"]
            for row in states
            if row["environment"] == "production"
        )
        for state in states:
            if state["active_version"] and not all(
                state[field] for field in ("updated_at", "updated_by", "reason")
            ):
                raise ModelRegistryError(
                    "Promoted environment audit metadata is incomplete."
                )
            if state["rollback_version"] and not state["active_version"]:
                raise ModelRegistryError(
                    "Rollback target has no active environment default."
                )
            # The v1 worker resolved production in both environments.
            versions = list(
                dict.fromkeys(
                    version
                    for version in (
                        production_active,
                        state["active_version"],
                        state["rollback_version"],
                    )
                    if version is not None
                )
            )
            if len(versions) > 2:
                raise ModelRegistryError(
                    "Preserving v1 selections requires more than two slots."
                )
            for slot, version in enumerate(versions, 1):
                attempt = connection.execute(
                    "SELECT attempt_id, decided_at, requested_by FROM promotion_attempts "
                    "WHERE environment = ? AND requested_version = ? AND outcome = 'approved' "
                    "ORDER BY decided_at DESC, attempt_id DESC LIMIT 1",
                    (state["environment"], version),
                ).fetchone()
                if attempt is None or not all(
                    attempt[field] for field in ("decided_at", "requested_by")
                ):
                    raise ModelRegistryError(
                        "Existing selection has no approved audit record."
                    )
                connection.execute(
                    "INSERT INTO registry_approved_versions VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        state["environment"],
                        slot,
                        version,
                        attempt["decided_at"],
                        attempt["requested_by"],
                        attempt["attempt_id"],
                    ),
                )
            default_preserved = (
                production_active is not None
                and production_active == state["active_version"]
            )
            connection.execute(
                "INSERT INTO registry_defaults VALUES (?, ?, ?, ?, ?, ?)",
                (
                    state["environment"],
                    production_active,
                    state["rollback_version"],
                    state["updated_at"] if default_preserved else migrated_at,
                    state["updated_by"] if default_preserved else actor,
                    state["reason"] if default_preserved else "v1 registry migration",
                ),
            )
            details = {
                "old_active": state["active_version"],
                "old_rollback": state["rollback_version"],
                "old_production_active": production_active,
                "new_active": production_active,
                "approved_versions": versions,
            }
            connection.execute(
                "INSERT INTO registry_maintenance_events VALUES (?, ?, 'registry_upgrade', ?, ?, ?, ?, ?, ?)",
                (
                    str(uuid4()),
                    state["environment"],
                    production_active,
                    production_active,
                    actor,
                    "v1 registry migration",
                    migrated_at,
                    json.dumps(details, sort_keys=True, separators=(",", ":")),
                ),
            )
        connection.execute(
            "UPDATE registry_metadata SET schema_version = ?, code_version = ? WHERE singleton = 1",
            ("vddai.model_registry.v2", "vddai.model_registry.sqlite.v2"),
        )
        if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise ModelRegistryError(
                "Migrated registry violates referential integrity."
            )
        from app.services.registry_v2 import validate_registry_state

        validate_registry_state(connection)
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


_SCHEMA = (
    "CREATE TABLE registry_candidate_metadata_v2 (model_version TEXT PRIMARY KEY "
    "REFERENCES model_candidates(model_version) ON DELETE RESTRICT, metadata_json TEXT NOT NULL)",
    "CREATE TABLE registry_approved_versions (environment TEXT NOT NULL CHECK "
    "(environment IN ('staging','production')), slot INTEGER NOT NULL CHECK (slot IN (1,2)), "
    "model_version TEXT NOT NULL REFERENCES model_candidates(model_version) ON DELETE RESTRICT, "
    "approved_at TEXT NOT NULL, approved_by TEXT NOT NULL, approval_attempt_id TEXT NOT NULL "
    "REFERENCES promotion_attempts(attempt_id) ON DELETE RESTRICT, PRIMARY KEY (environment, slot), "
    "UNIQUE (environment, model_version))",
    "CREATE TABLE registry_defaults (environment TEXT PRIMARY KEY CHECK "
    "(environment IN ('staging','production')), active_version TEXT, rollback_version TEXT, "
    "updated_at TEXT NOT NULL, updated_by TEXT NOT NULL, reason TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS registry_maintenance_events (event_id TEXT PRIMARY KEY, environment TEXT NOT NULL "
    "CHECK (environment IN ('staging','production')), event_type TEXT NOT NULL "
    "CHECK (event_type IN ('registry_upgrade','registry_downgrade','retire_rollback','remove_slot')), model_version TEXT "
    "REFERENCES model_candidates(model_version) ON DELETE RESTRICT, active_version TEXT, "
    "actor TEXT NOT NULL, reason TEXT NOT NULL, occurred_at TEXT NOT NULL, details_json TEXT NOT NULL)",
)


def downgrade_registry_v1(
    db: Session, *, registry_path: Path, backup_path: Path, actor: str, reason: str
) -> None:
    """Downgrade only when the original v1 state and audit remain representable."""
    if not actor.strip() or not reason.strip():
        raise ModelRegistryError("Downgrade actor and reason are required.")
    control = db.scalar(
        select(PredictionAdmissionControl)
        .where(PredictionAdmissionControl.id == 1)
        .with_for_update()
    )
    if control is None or not control.maintenance_paused:
        raise ModelRegistryError("Registry downgrade requires paused admission.")
    if db.scalar(
        select(Prediction.id)
        .where(
            Prediction.status.in_(
                (PredictionStatus.QUEUED.value, PredictionStatus.PROCESSING.value)
            )
        )
        .limit(1)
    ):
        raise ModelRegistryError("Outstanding predictions prevent registry downgrade.")
    source = registry_path.resolve()
    target = backup_path.resolve()
    if source == target or not source.is_file():
        raise ModelRegistryError("Registry or backup path is invalid.")
    with target.open("xb"):
        pass
    connection = sqlite3.connect(f"{source.as_uri()}?mode=rw", uri=True, timeout=1)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        before_backup = connection.execute("PRAGMA data_version").fetchone()[0]
        with sqlite3.connect(target) as backup:
            connection.backup(backup)
            if backup.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ModelRegistryError("Registry backup integrity check failed.")
        connection.execute("BEGIN IMMEDIATE")
        if connection.execute("PRAGMA data_version").fetchone()[0] != before_backup:
            raise ModelRegistryError("Registry changed while its backup was taken.")
        metadata = connection.execute(
            "SELECT schema_version FROM registry_metadata WHERE singleton=1"
        ).fetchone()
        if metadata is None or metadata["schema_version"] != "vddai.model_registry.v2":
            raise ModelRegistryError("Registry is not a supported v2 registry.")
        if connection.execute(
            "SELECT 1 FROM registry_approved_versions WHERE slot=2 LIMIT 1"
        ).fetchone():
            raise ModelRegistryError("Second registry slot prevents downgrade.")
        states = connection.execute(
            "SELECT d.environment, d.active_version, d.rollback_version, e.active_version AS old_active, e.rollback_version AS old_rollback FROM registry_defaults d JOIN registry_environments e ON e.environment=d.environment"
        ).fetchall()
        if len(states) != 2:
            raise ModelRegistryError("Registry environments are incomplete.")
        production_active = next(
            row["old_active"] for row in states if row["environment"] == "production"
        )
        for row in states:
            slot = connection.execute(
                "SELECT model_version FROM registry_approved_versions WHERE environment=? AND slot=1",
                (row["environment"],),
            ).fetchone()
            old_versions = {
                version
                for version in (
                    production_active,
                    row["old_active"],
                    row["old_rollback"],
                )
                if version is not None
            }
            slot_versions = {slot["model_version"]} if slot else set()
            if (
                row["active_version"] != production_active
                or row["rollback_version"] != row["old_rollback"]
                or slot_versions != old_versions
            ):
                raise ModelRegistryError(
                    "Registry defaults cannot be represented by v1."
                )
        for row in connection.execute(
            "SELECT c.model_version, c.package_id, c.metadata_json, m.metadata_json AS metadata_v2 FROM model_candidates c LEFT JOIN registry_candidate_metadata_v2 m ON m.model_version=c.model_version"
        ):
            candidate = ModelCandidate.model_validate_json(row["metadata_json"])
            versioned = ModelCandidateV2.model_validate_json(row["metadata_v2"])
            if (
                candidate.model_version != row["model_version"]
                or candidate.package_id != row["package_id"]
                or versioned.model_family != "resnet18_knn"
                or versioned.model_version != candidate.model_version
                or versioned.model_dump(exclude={"schema_version", "model_family"})
                != candidate.model_dump(exclude={"schema_version"})
            ):
                raise ModelRegistryError("Registry contains a v2-only candidate.")
        decided = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        for row in states:
            connection.execute(
                "INSERT INTO registry_maintenance_events VALUES (?, ?, 'registry_downgrade', ?, ?, ?, ?, ?, '{}')",
                (
                    str(uuid4()),
                    row["environment"],
                    row["active_version"],
                    row["active_version"],
                    actor,
                    reason,
                    decided,
                ),
            )
        connection.execute("DROP TABLE registry_approved_versions")
        connection.execute("DROP TABLE registry_defaults")
        connection.execute("DROP TABLE registry_candidate_metadata_v2")
        connection.execute(
            "UPDATE registry_metadata SET schema_version='vddai.model_registry.v1', code_version='vddai.model_registry.sqlite.v1' WHERE singleton=1"
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
