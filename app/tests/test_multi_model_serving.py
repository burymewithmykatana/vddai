"""Admission pinning and registry transition integration coverage."""

from io import BytesIO
from pathlib import Path
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.contracts.model_registry import ModelStage
from app.core.config import settings
from app.db.base import Base
from app.models.prediction import Prediction
from app.models.prediction_admission import PredictionAdmissionControl
from app.models.user import User
from app.services.anomaly_inference_service import AnomalyInferenceService
from app.services.image_storage_service import ImageStorageError, StoredImage
from app.services.model_registry import ModelRegistry
from app.services.model_registry import ModelRegistryError
from app.services.prediction_admission_service import (
    PredictionAdmissionService,
    PredictionAdmissionUnavailableError,
)
from app.services.promoted_model_resolver import (
    PromotedModelResolver,
    UnapprovedModelVersionError,
)
from app.services.registry_v2 import RegistryV2
from app.services.registry_v2_migration import migrate_registry_v2
from app.tests.model_package_fixtures import write_package_fixture
from app.tests.test_model_registry import CRITERIA, _candidate, _load_package, _smoke
from app.workers.prediction_worker import PredictionRetryPolicy, process_next_prediction


@pytest.fixture
def environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    packages = {}
    candidates = []
    registry = ModelRegistry(tmp_path / "registry.db", repository_root=tmp_path)
    for number, threshold in enumerate((2.0, 3.0)):
        fixture = write_package_fixture(
            tmp_path / f"package-{number}", threshold=threshold
        )
        package = _load_package(fixture)
        candidate = _candidate(tmp_path, fixture, package, run_id=f"run-{number}")
        packages[candidate.model_version] = package
        candidates.append(candidate)
        registry.register_candidate(candidate)
        for stage in (ModelStage.STAGING, ModelStage.PRODUCTION):
            registry.promote(
                candidate.model_version,
                environment=stage,
                requested_by="operator",
                reason="fixture",
                criteria=CRITERIA,
                package_validator=lambda _, package=package: package,
                smoke_inference=_smoke,
            )
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = Session(engine, expire_on_commit=False)
    db.add(PredictionAdmissionControl(id=1, maintenance_paused=True))
    user = User(
        email="owner@example.test",
        hashed_password="fixture",
        is_active=True,
        is_admin=False,
    )
    db.add(user)
    db.commit()
    migrate_registry_v2(
        db,
        registry_path=registry.database_path,
        backup_path=tmp_path / "backup.db",
        repository_root=tmp_path,
        actor="operator",
        package_validator=lambda c: packages[c.model_version],
    )
    db.commit()
    control = db.get(PredictionAdmissionControl, 1)
    control.maintenance_paused = False
    db.commit()
    monkeypatch.setattr(settings, "MODEL_REGISTRY_PATH", str(registry.database_path))
    monkeypatch.setattr(settings, "MODEL_ARTIFACT_ROOT", str(tmp_path))

    def service(selection, **_):
        return AnomalyInferenceService(package=packages[selection.model_version])

    monkeypatch.setattr(
        "app.workers.prediction_worker.get_pinned_inference_service", service
    )
    monkeypatch.setattr("app.services.registry_v2._load_fresh_service", service)
    yield db, user, candidates, registry
    db.close()
    engine.dispose()


def _png() -> bytes:
    output = BytesIO()
    Image.new("RGB", (16, 16), (0, 0, 0)).save(output, format="PNG")
    return output.getvalue()


def test_admission_pin_survives_default_change_and_unknown_is_non_disclosing(
    environment, tmp_path: Path
):
    db, user, candidates, old_registry = environment
    a, b = candidates
    stored = StoredImage(
        object_key="predictions/test.png", format="PNG", width=16, height=16
    )
    service = PredictionAdmissionService()
    prediction = service.admit_prediction(db, user_id=user.id, stored_image=stored)
    db.commit()
    assert prediction.selected_model_version == b.model_version
    assert prediction.selected_package_id == b.package_id
    assert prediction.selected_package_manifest_sha256 == b.package_manifest_sha256
    with pytest.raises(UnapprovedModelVersionError):
        service.admit_prediction(
            db, user_id=user.id, stored_image=stored, model_version="unknown-version"
        )
    db.rollback()
    control = db.get(PredictionAdmissionControl, 1)
    control.maintenance_paused = True
    db.commit()
    with pytest.raises(PredictionAdmissionUnavailableError):
        service.admit_prediction(db, user_id=user.id, stored_image=stored)
    db.rollback()
    RegistryV2(old_registry.database_path, repository_root=tmp_path).set_default(
        db,
        environment=ModelStage.PRODUCTION,
        model_version=a.model_version,
        actor="operator",
        reason="rollback rehearsal",
        criteria=CRITERIA,
        smoke_image=_png(),
        rollback=True,
    )
    db.commit()
    control = db.get(PredictionAdmissionControl, 1)
    control.maintenance_paused = False
    db.commit()

    class Storage:
        def read(self, key):
            return _png()

    assert process_next_prediction(db, storage_service=Storage())
    db.refresh(prediction)
    assert prediction.model_version == b.package_id
    assert prediction.selected_model_version == b.model_version
    assert prediction.model_lineage["package_id"] == b.package_id
    resolver = PromotedModelResolver(
        old_registry.database_path, repository_root=tmp_path
    )
    assert (
        resolver.resolve_for_admission(ModelStage.PRODUCTION).model_version
        == a.model_version
    )
    with pytest.raises(ValueError, match="immutable"):
        prediction.selected_model_version = a.model_version


def test_retiring_rollback_requires_pause_expected_target_and_no_jobs(
    environment, tmp_path: Path
):
    db, user, candidates, old_registry = environment
    a, b = candidates
    registry = RegistryV2(old_registry.database_path, repository_root=tmp_path)
    args = dict(
        environment=ModelStage.PRODUCTION,
        model_version=a.model_version,
        actor="operator",
        reason="planned slot rotation",
    )
    with pytest.raises(ModelRegistryError, match="paused"):
        registry.retire_rollback(db, **args)
    db.rollback()
    stored = StoredImage(
        object_key="predictions/test.png", format="PNG", width=16, height=16
    )
    prediction = PredictionAdmissionService().admit_prediction(
        db, user_id=user.id, stored_image=stored, model_version=a.model_version
    )
    db.commit()
    db.get(PredictionAdmissionControl, 1).maintenance_paused = True
    db.commit()
    with pytest.raises(ModelRegistryError, match="Outstanding"):
        registry.retire_rollback(db, **args)
    db.rollback()

    class Storage:
        def read(self, key):
            return _png()

    assert process_next_prediction(db, storage_service=Storage())
    db.refresh(prediction)
    with pytest.raises(ModelRegistryError, match="does not match"):
        registry.retire_rollback(db, **{**args, "model_version": b.model_version})
    db.rollback()
    registry.retire_rollback(db, **args)
    db.commit()
    registry.remove(db, **args)
    db.commit()
    with sqlite3.connect(old_registry.database_path) as connection:
        state = connection.execute(
            "SELECT active_version, rollback_version FROM registry_defaults WHERE environment='production'"
        ).fetchone()
        events = connection.execute(
            "SELECT event_type, model_version FROM registry_maintenance_events WHERE event_type IN ('retire_rollback', 'remove_slot') ORDER BY rowid"
        ).fetchall()
    assert state == (b.model_version, None)
    assert events == [
        ("retire_rollback", a.model_version),
        ("remove_slot", a.model_version),
    ]


def test_corrupt_one_pinned_package_does_not_block_other(environment, tmp_path: Path):
    db, user, candidates, _ = environment
    a, b = candidates
    admission = PredictionAdmissionService()
    first = admission.admit_prediction(
        db,
        user_id=user.id,
        stored_image=StoredImage("predictions/a.png", "PNG", 16, 16),
        model_version=a.model_version,
    )
    db.commit()
    second = admission.admit_prediction(
        db,
        user_id=user.id,
        stored_image=StoredImage("predictions/b.png", "PNG", 16, 16),
        model_version=b.model_version,
    )
    db.commit()
    (tmp_path / a.package_manifest_path).write_text("{}", encoding="utf-8")

    class Storage:
        def read(self, key):
            return _png()

    assert not process_next_prediction(db, storage_service=Storage())
    assert process_next_prediction(db, storage_service=Storage())
    db.refresh(first)
    db.refresh(second)
    assert first.status == "failed"
    assert first.failure_code == "inference_failed"
    assert second.status == "completed"
    assert second.model_version == b.package_id


def test_retry_after_rollback_and_worker_restart_keeps_pinned_identity(
    environment, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    db, user, candidates, old_registry = environment
    a, b = candidates
    job = PredictionAdmissionService().admit_prediction(
        db,
        user_id=user.id,
        stored_image=StoredImage("predictions/retry.png", "PNG", 16, 16),
    )
    db.commit()
    clock = [datetime.now(UTC).replace(tzinfo=None) + timedelta(seconds=2)]
    monkeypatch.setattr(
        "app.workers.prediction_worker._utc_now_naive", lambda: clock[0]
    )

    class Storage:
        failing = True

        def read(self, key):
            if self.failing:
                raise ImageStorageError("transient test failure")
            return _png()

    storage = Storage()
    policy = PredictionRetryPolicy(
        max_attempts=3, retry_delay_seconds=1, attempt_lease_seconds=60
    )
    assert not process_next_prediction(db, storage_service=storage, retry_policy=policy)
    db.refresh(job)
    assert job.status == "processing" and job.next_attempt_at is not None
    db.get(PredictionAdmissionControl, 1).maintenance_paused = True
    db.commit()
    registry = RegistryV2(old_registry.database_path, repository_root=tmp_path)
    registry.set_default(
        db,
        environment=ModelStage.PRODUCTION,
        model_version=a.model_version,
        actor="operator",
        reason="retry test",
        criteria=CRITERIA,
        smoke_image=_png(),
        rollback=True,
    )
    db.commit()
    with pytest.raises(ModelRegistryError, match="Outstanding"):
        registry.retire_rollback(
            db,
            environment=ModelStage.PRODUCTION,
            model_version=b.model_version,
            actor="operator",
            reason="retry test",
        )
    db.rollback()
    db.get(PredictionAdmissionControl, 1).maintenance_paused = False
    db.commit()
    clock[0] += timedelta(seconds=2)
    storage.failing = False
    with Session(db.get_bind(), expire_on_commit=False) as restarted_worker:
        assert process_next_prediction(
            restarted_worker, storage_service=storage, retry_policy=policy
        )
    db.refresh(job)
    assert job.attempt_count == 2
    assert job.model_version == b.package_id
    assert job.selected_model_version == b.model_version
    assert job.selected_package_manifest_sha256 == b.package_manifest_sha256


def test_registry_mutation_refuses_inconsistent_existing_state(
    environment, tmp_path: Path
):
    db, _, candidates, old_registry = environment
    a, _ = candidates
    db.get(PredictionAdmissionControl, 1).maintenance_paused = True
    db.commit()
    with sqlite3.connect(old_registry.database_path) as connection:
        connection.execute(
            "UPDATE registry_defaults SET rollback_version='unapproved-version' WHERE environment='production'"
        )
    registry = RegistryV2(old_registry.database_path, repository_root=tmp_path)
    with pytest.raises(ModelRegistryError, match="not approved"):
        registry.retire_rollback(
            db,
            environment=ModelStage.PRODUCTION,
            model_version=a.model_version,
            actor="operator",
            reason="corruption test",
        )
    with sqlite3.connect(old_registry.database_path) as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM registry_maintenance_events WHERE event_type='retire_rollback'"
            ).fetchone()[0]
            == 0
        )


def test_detached_reattached_and_merged_jobs_keep_original_selection(environment):
    db, user, (a, b), _ = environment
    prediction = PredictionAdmissionService().admit_prediction(
        db,
        user_id=user.id,
        model_version=b.model_version,
        stored_image=StoredImage(
            object_key="synthetic.png", format="PNG", width=16, height=16
        ),
    )
    db.commit()
    db.expunge(prediction)
    for field in (
        "selected_model_version",
        "selected_package_id",
        "selected_package_manifest_sha256",
    ):
        with pytest.raises(ValueError, match="immutable"):
            setattr(prediction, field, getattr(a, field.removeprefix("selected_")))
    db.add(prediction)
    db.commit()
    db.expunge(prediction)
    # Detached data from an external ORM caller can reach merge without using a setter.
    prediction.__dict__["selected_package_id"] = "changed"
    with pytest.raises(ValueError, match="immutable"):
        db.merge(prediction)
    db.rollback()
    assert db.get(Prediction, prediction.id).selected_package_id == b.package_id


@pytest.mark.parametrize(
    "member",
    ["Package run manifest", "Promoted threshold artifact", "Feature-bank archive"],
)
def test_changed_bytes_after_resolution_fail_the_pinned_job(
    environment, tmp_path, monkeypatch, member
):
    from app.services import anomaly_inference_service, model_package_loader

    db, user, candidates, _ = environment
    selected = candidates[0]
    job = PredictionAdmissionService().admit_prediction(
        db,
        user_id=user.id,
        stored_image=StoredImage("predictions/race.png", "PNG", 16, 16),
        model_version=selected.model_version,
    )
    db.commit()
    anomaly_inference_service._clear_inference_cache()
    monkeypatch.setattr(
        "app.workers.prediction_worker.get_pinned_inference_service",
        anomaly_inference_service.get_pinned_inference_service,
    )
    original_read = model_package_loader._read_artifact
    replaced = []

    def replace_before_consumption(path, *, artifact_name, limit):
        if artifact_name == member:
            path.write_bytes(path.read_bytes() + b" ")
            replaced.append(artifact_name)
        return original_read(path, artifact_name=artifact_name, limit=limit)

    monkeypatch.setattr(
        model_package_loader, "_read_artifact", replace_before_consumption
    )
    assert not process_next_prediction(db)
    db.refresh(job)
    assert replaced == [member]
    assert job.status == "failed" and job.failure_code == "inference_failed"
    assert job.selected_model_version == selected.model_version
    assert job.selected_package_id == selected.package_id
    assert job.selected_package_manifest_sha256 == selected.package_manifest_sha256
    assert (
        job.model_version is None
        and job.model_lineage is None
        and job.anomaly_score is None
    )
