"""PostgreSQL admission/maintenance race through retry and worker restart."""

from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
import os
import threading

import pytest
from PIL import Image
from sqlalchemy.orm import Session, sessionmaker

from app.contracts.model_registry import ModelStage
from app.core.config import settings
from app.models import Prediction, PredictionAdmissionControl, User
from app.services.anomaly_inference_service import AnomalyInferenceService
from app.services.image_storage_service import ImageStorageError, StoredImage
from app.services.model_registry import ModelRegistry
from app.services.prediction_admission_service import PredictionAdmissionService
from app.services.promoted_model_resolver import PromotedModelResolver
from app.services.registry_maintenance import pause_admission
from app.services.registry_v2 import RegistryV2
from app.services.registry_v2_migration import migrate_registry_v2
from app.tests.model_package_fixtures import write_package_fixture
from app.tests.test_model_registry import CRITERIA, _candidate, _load_package, _smoke
from app.tests.test_prediction_admission_postgres import postgres_engine
from app.workers.prediction_worker import PredictionRetryPolicy, process_next_prediction

pytestmark = [
    pytest.mark.postgres_integration,
    pytest.mark.w7_production_gate,
    pytest.mark.skipif(
        not os.environ.get("VDDAI_TEST_POSTGRES_DATABASE_URL"),
        reason="Disposable PostgreSQL URL not configured",
    ),
]


def test_admission_racing_rollback_keeps_selection_across_retry_and_restart(
    postgres_engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    factory = sessionmaker(bind=postgres_engine, expire_on_commit=False)
    registry = ModelRegistry(tmp_path / "registry.db", repository_root=tmp_path)
    candidates, packages = [], {}
    for number, threshold in enumerate((2.0, 3.0)):
        fixture = write_package_fixture(
            tmp_path / f"candidate-{number}", threshold=threshold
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
                requested_by="test-operator",
                reason="synthetic",
                criteria=CRITERIA,
                package_validator=lambda _, p=package: p,
                smoke_inference=_smoke,
            )
    a, b = candidates
    with factory() as db:
        pause_admission(db, reason="registry_migration")
        migrate_registry_v2(
            db,
            registry_path=registry.database_path,
            backup_path=tmp_path / "backup.db",
            repository_root=tmp_path,
            actor="test-operator",
            package_validator=lambda c: packages[c.model_version],
        )
        db.commit()
        db.get(PredictionAdmissionControl, 1).maintenance_paused = False
        user = User(
            email="race@example.test",
            hashed_password="test",
            is_active=True,
            is_admin=False,
        )
        db.add(user)
        db.commit()
        user_id = user.id
    monkeypatch.setattr(settings, "MODEL_REGISTRY_PATH", str(registry.database_path))
    monkeypatch.setattr(settings, "MODEL_ARTIFACT_ROOT", str(tmp_path))

    def service(selection, **_):
        return AnomalyInferenceService(package=packages[selection.model_version])

    monkeypatch.setattr(
        "app.workers.prediction_worker.get_pinned_inference_service", service
    )
    monkeypatch.setattr("app.services.registry_v2._load_fresh_service", service)
    original_resolve = PromotedModelResolver.resolve_for_admission
    entered, release, paused = threading.Event(), threading.Event(), threading.Event()
    errors, job_ids = [], []

    def blocked_resolve(self, environment, requested_version=None):
        result = original_resolve(self, environment, requested_version)
        entered.set()
        if not release.wait(timeout=10):
            raise TimeoutError("Admission release timed out")
        return result

    monkeypatch.setattr(PromotedModelResolver, "resolve_for_admission", blocked_resolve)

    def admit():
        try:
            with factory() as db:
                row = PredictionAdmissionService().admit_prediction(
                    db,
                    user_id=user_id,
                    stored_image=StoredImage("predictions/race.png", "PNG", 16, 16),
                )
                db.commit()
                job_ids.append(row.id)
        except BaseException as exc:
            errors.append(exc)

    def maintenance():
        try:
            with factory() as db:
                pause_admission(db, reason="rollback_test")
                paused.set()
                output = BytesIO()
                Image.new("RGB", (16, 16)).save(output, format="PNG")
                RegistryV2(
                    registry.database_path, repository_root=tmp_path
                ).set_default(
                    db,
                    environment=ModelStage.PRODUCTION,
                    model_version=a.model_version,
                    actor="test-operator",
                    reason="synthetic rollback",
                    criteria=CRITERIA,
                    smoke_image=output.getvalue(),
                    rollback=True,
                )
                db.commit()
        except BaseException as exc:
            errors.append(exc)

    first, second = threading.Thread(target=admit), threading.Thread(target=maintenance)
    first.start()
    assert entered.wait(timeout=10)
    second.start()
    try:
        assert not paused.wait(timeout=0.2)
    finally:
        release.set()
        first.join(timeout=10)
        second.join(timeout=10)
    assert not first.is_alive() and not second.is_alive()
    assert not errors and paused.is_set() and len(job_ids) == 1
    monkeypatch.setattr(
        PromotedModelResolver, "resolve_for_admission", original_resolve
    )
    clock = [datetime.now(UTC).replace(tzinfo=None) + timedelta(seconds=2)]
    monkeypatch.setattr(
        "app.workers.prediction_worker._utc_now_naive", lambda: clock[0]
    )

    class Storage:
        fail = True

        def read(self, key):
            if self.fail:
                raise ImageStorageError("synthetic temporary outage")
            output = BytesIO()
            Image.new("RGB", (16, 16)).save(output, format="PNG")
            return output.getvalue()

    storage = Storage()
    policy = PredictionRetryPolicy(3, 1, 60)
    with factory() as db:
        assert not process_next_prediction(
            db, storage_service=storage, retry_policy=policy
        )
        row = db.get(Prediction, job_ids[0])
        assert (
            row.selected_model_version == b.model_version
            and row.next_attempt_at is not None
        )
    clock[0] += timedelta(seconds=2)
    storage.fail = False
    with factory() as restarted:
        assert process_next_prediction(
            restarted, storage_service=storage, retry_policy=policy
        )
        row = restarted.get(Prediction, job_ids[0])
        assert row.attempt_count == 2 and row.model_version == b.package_id
        assert row.selected_model_version == b.model_version
        assert row.selected_package_manifest_sha256 == b.package_manifest_sha256
