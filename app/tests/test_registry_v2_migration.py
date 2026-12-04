"""Regression tests for migration of existing registry audit and pointers."""

from pathlib import Path
import sqlite3
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.contracts.model_registry import ModelStage, patchcore_package_id
from app.db.base import Base
from app.models.prediction_admission import PredictionAdmissionControl
from app.services.model_registry import ModelRegistry, ModelRegistryError
from app.services.promoted_model_resolver import (
    PromotedModelResolutionError,
    PromotedModelResolver,
)
from app.services.registry_v2_migration import (
    downgrade_registry_v1,
    migrate_registry_v2,
)
from app.tests.test_model_registry import _candidate, _load_package, _smoke, CRITERIA
from app.tests.model_package_fixtures import write_package_fixture


def test_patchcore_package_id_uses_entire_canonical_manifest_digest() -> None:
    assert patchcore_package_id("sha256:" + "a" * 64) == "patchcore-" + "a" * 64
    with pytest.raises(ValueError):
        patchcore_package_id("sha256:" + "A" * 64)


def test_empty_registry_migrates_without_fabricated_promotion(tmp_path: Path) -> None:
    registry = ModelRegistry(tmp_path / "registry.db", repository_root=tmp_path)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(PredictionAdmissionControl(id=1, maintenance_paused=True))
        db.commit()
        migrate_registry_v2(
            db,
            registry_path=registry.database_path,
            backup_path=tmp_path / "backup.db",
            repository_root=tmp_path,
            actor="test-operator",
            package_validator=lambda candidate: pytest.fail("no candidates"),
        )
        db.commit()
    resolver = PromotedModelResolver(registry.database_path, repository_root=tmp_path)
    with pytest.raises(PromotedModelResolutionError, match="no default"):
        resolver.resolve_for_admission(ModelStage.PRODUCTION)
    assert (tmp_path / "backup.db").is_file()
    with Session(engine) as db:
        downgrade_registry_v1(
            db,
            registry_path=registry.database_path,
            backup_path=tmp_path / "v2-backup.db",
            actor="test-operator",
            reason="downgrade test",
        )
        db.commit()
        migrate_registry_v2(
            db,
            registry_path=registry.database_path,
            backup_path=tmp_path / "second-backup.db",
            repository_root=tmp_path,
            actor="test-operator",
            package_validator=lambda candidate: pytest.fail("no candidates"),
        )
        db.commit()
    with sqlite3.connect(registry.database_path) as connection:
        events = connection.execute(
            "SELECT event_type FROM registry_maintenance_events ORDER BY rowid"
        ).fetchall()
    assert [row[0] for row in events].count("registry_upgrade") == 4
    assert [row[0] for row in events].count("registry_downgrade") == 2


def test_migration_preserves_promoted_version_and_audit(tmp_path: Path) -> None:
    fixture = write_package_fixture(tmp_path / "baseline")
    package = _load_package(fixture)
    candidate = _candidate(tmp_path, fixture, package, run_id="run-a")
    registry = ModelRegistry(tmp_path / "registry.db", repository_root=tmp_path)
    registry.register_candidate(candidate)
    for stage in (ModelStage.STAGING, ModelStage.PRODUCTION):
        registry.promote(
            candidate.model_version,
            environment=stage,
            requested_by="operator",
            reason="test",
            criteria=CRITERIA,
            package_validator=lambda _: package,
            smoke_inference=_smoke,
        )
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(PredictionAdmissionControl(id=1, maintenance_paused=True))
        db.commit()
        migrate_registry_v2(
            db,
            registry_path=registry.database_path,
            backup_path=tmp_path / "backup.db",
            repository_root=tmp_path,
            actor="test-operator",
            package_validator=lambda _: package,
        )
        db.commit()
    selection = PromotedModelResolver(
        registry.database_path, repository_root=tmp_path
    ).resolve_for_admission(ModelStage.PRODUCTION)
    assert selection.model_version == candidate.model_version
    assert selection.package_id == candidate.package_id
    with sqlite3.connect(registry.database_path) as connection:
        record = json.loads(
            connection.execute(
                "SELECT metadata_json FROM registry_candidate_metadata_v2 WHERE model_version=?",
                (candidate.model_version,),
            ).fetchone()[0]
        )
        record["dataset_version"] = "tampered"
        connection.execute(
            "UPDATE registry_candidate_metadata_v2 SET metadata_json=? WHERE model_version=?",
            (json.dumps(record), candidate.model_version),
        )
    with Session(engine) as db:
        with pytest.raises(ModelRegistryError, match="v2-only"):
            downgrade_registry_v1(
                db,
                registry_path=registry.database_path,
                backup_path=tmp_path / "incompatible-backup.db",
                actor="test-operator",
                reason="test",
            )


def test_migration_refuses_unpaused_admission(tmp_path: Path) -> None:
    registry = ModelRegistry(tmp_path / "registry.db", repository_root=tmp_path)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(PredictionAdmissionControl(id=1, maintenance_paused=False))
        db.commit()
        with pytest.raises(ModelRegistryError, match="paused"):
            migrate_registry_v2(
                db,
                registry_path=registry.database_path,
                backup_path=tmp_path / "backup.db",
                repository_root=tmp_path,
                actor="operator",
                package_validator=lambda candidate: pytest.fail("no candidates"),
            )
    assert not (tmp_path / "backup.db").exists()


@pytest.mark.parametrize(
    "stages,production,missing_approval,expected_error",
    [
        ((0,), None, False, None),
        ((0, 1), 0, False, None),
        ((0, 1, 2), 0, False, "two slots"),
        ((0, 1), 0, True, "approved audit"),
    ],
)
def test_migration_preserves_effective_staging_default_or_aborts(
    tmp_path, stages, production, missing_approval, expected_error
):
    registry = ModelRegistry(tmp_path / "registry.db", repository_root=tmp_path)
    packages = {}
    versions = []
    for number in stages:
        fixture = write_package_fixture(tmp_path / str(number), threshold=2.0 + number)
        package = _load_package(fixture)
        candidate = _candidate(tmp_path, fixture, package, run_id=f"run-{number}")
        versions.append(candidate.model_version)
        packages[candidate.model_version] = package
        registry.register_candidate(candidate)
        destinations = [ModelStage.STAGING]
        if number == production:
            destinations.append(ModelStage.PRODUCTION)
        for stage in destinations:
            registry.promote(
                candidate.model_version,
                environment=stage,
                requested_by="v1-owner",
                reason="v1 promotion",
                criteria=CRITERIA,
                package_validator=lambda _, package=package: package,
                smoke_inference=_smoke,
            )
    with sqlite3.connect(registry.database_path) as connection:
        if missing_approval:
            connection.execute(
                "DELETE FROM promotion_attempts WHERE requested_version=? AND environment='staging'",
                (versions[production],),
            )
        original_states = connection.execute(
            "SELECT * FROM registry_environments ORDER BY environment"
        ).fetchall()
        original_audit = connection.execute(
            "SELECT * FROM promotion_attempts ORDER BY attempt_id"
        ).fetchall()

    resolver = PromotedModelResolver(registry.database_path, repository_root=tmp_path)
    if production is None:
        with pytest.raises(PromotedModelResolutionError, match="No production model"):
            resolver.resolve()
    else:
        assert resolver.resolve().model_version == versions[production]

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(PredictionAdmissionControl(id=1, maintenance_paused=True))
        db.commit()
        args = dict(
            registry_path=registry.database_path,
            repository_root=tmp_path,
            backup_path=tmp_path / "v1-backup.db",
            actor="migration-owner",
            package_validator=lambda candidate: packages[candidate.model_version],
        )
        if expected_error:
            with pytest.raises(ModelRegistryError, match=expected_error):
                migrate_registry_v2(db, **args)
            db.rollback()
        else:
            migrate_registry_v2(db, **args)
            db.commit()
        assert db.get(PredictionAdmissionControl, 1).maintenance_paused

        with sqlite3.connect(registry.database_path) as connection:
            assert (
                connection.execute(
                    "SELECT * FROM registry_environments ORDER BY environment"
                ).fetchall()
                == original_states
            )
            assert (
                connection.execute(
                    "SELECT * FROM promotion_attempts ORDER BY attempt_id"
                ).fetchall()
                == original_audit
            )
            if expected_error:
                assert (
                    connection.execute(
                        "SELECT schema_version FROM registry_metadata"
                    ).fetchone()[0]
                    == "vddai.model_registry.v1"
                )
                assert not connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='registry_defaults'"
                ).fetchone()
                return
            effective = versions[production] if production is not None else None
            rollback = versions[-2] if len(versions) > 1 else None
            assert connection.execute(
                "SELECT active_version, rollback_version, updated_by FROM registry_defaults WHERE environment='staging'"
            ).fetchone() == (effective, rollback, "migration-owner")
            approved = list(
                dict.fromkeys(v for v in (effective, versions[-1], rollback) if v)
            )
            assert [
                r[0]
                for r in connection.execute(
                    "SELECT model_version FROM registry_approved_versions WHERE environment='staging' ORDER BY slot"
                )
            ] == approved
            details = connection.execute(
                "SELECT details_json FROM registry_maintenance_events WHERE environment='staging' AND event_type='registry_upgrade'"
            ).fetchone()[0]
            assert json.loads(details) == dict(
                old_active=versions[-1],
                old_rollback=rollback,
                old_production_active=effective,
                new_active=effective,
                approved_versions=approved,
            )
        if effective is None:
            with pytest.raises(PromotedModelResolutionError, match="no default"):
                resolver.resolve_for_admission(ModelStage.STAGING)
            with pytest.raises(PromotedModelResolutionError, match="no default"):
                resolver.resolve_for_admission(ModelStage.STAGING, versions[-1])
        else:
            assert (
                resolver.resolve_for_admission(ModelStage.STAGING).model_version
                == effective
            )
            assert (
                resolver.resolve_for_admission(
                    ModelStage.STAGING, versions[-1]
                ).model_version
                == versions[-1]
            )
        assert (
            resolver.resolve_approved_candidate(
                ModelStage.STAGING, versions[-1]
            ).model_version
            == versions[-1]
        )
        downgrade_args = dict(
            registry_path=registry.database_path,
            backup_path=tmp_path / "v2-backup.db",
            actor="migration-owner",
            reason="verify compatibility",
        )
        if len(approved) > 1:
            with pytest.raises(ModelRegistryError, match="Second registry slot"):
                downgrade_registry_v1(db, **downgrade_args)
        else:
            downgrade_registry_v1(db, **downgrade_args)
            assert (
                registry.get_environment(ModelStage.STAGING)["active_version"]
                == versions[-1]
            )
