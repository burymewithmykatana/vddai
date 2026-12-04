import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest
import sqlalchemy as sa
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.api import deps
from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import create_database_engine
from app.main import app
from app.models import Prediction, PredictionFeedback, PredictionStatus, User
from app.tests.test_prediction_model_selection_migration import (
    migration_database,  # noqa: F401
)
from app.tests.test_prediction_worker_postgres import postgres_engine  # noqa: F401
from app.tests.test_prediction_worker_reliability import result_for

PACKAGE = "fixture-feedback-v1"
NOW = datetime(2026, 12, 4, 10)
UNAVAILABLE = {
    "detail": "Prediction feedback is temporarily unavailable. Try again later."
}


@contextmanager
def feedback_api(engine, monkeypatch):
    class FeedbackTestSession(Session):
        pass

    sessions = sessionmaker(engine, class_=FeedbackTestSession)

    with monkeypatch.context() as patch:
        patch.setattr(deps, "SessionLocal", sessions)
        client = TestClient(app)
        try:
            yield client, sessions
        finally:
            client.close()


@pytest.fixture
def sqlite_api(tmp_path, monkeypatch):
    engine = create_database_engine(
        f"sqlite:///{(tmp_path / 'feedback.db').as_posix()}"
    )
    Base.metadata.create_all(engine)
    try:
        with feedback_api(engine, monkeypatch) as api:
            yield api
    finally:
        engine.dispose()


def seed_user(db, name, *, active=True, admin=False):
    user = User(
        email=f"{name}@example.com",
        hashed_password="synthetic-development-data",
        is_active=active,
        is_admin=admin,
    )
    db.add(user)
    db.flush()
    return user.id


def seed_prediction(db, user_id, state=PredictionStatus.COMPLETED):
    prediction = Prediction(
        user_id=user_id,
        image_object_key="predictions/feedback-fixture.png",
        image_format="PNG",
        image_width=16,
        image_height=16,
        status=PredictionStatus.QUEUED,
        created_at=NOW,
        selected_model_version="fixture-feedback-version",
        selected_package_id=PACKAGE,
        selected_package_manifest_sha256="sha256:" + "a" * 64,
    )
    if state is not PredictionStatus.QUEUED:
        attempt = prediction.start_processing(
            at=NOW, lease_expires_at=NOW + timedelta(minutes=1)
        )
        if state in {PredictionStatus.COMPLETED, PredictionStatus.NEEDS_REVIEW}:
            prediction.complete(result_for(PACKAGE), expected_attempt=attempt, at=NOW)
            prediction.status = state
        elif state is PredictionStatus.FAILED:
            prediction.fail(expected_attempt=attempt, error_message="fixture", at=NOW)
    db.add(prediction)
    db.flush()
    return prediction.id


def auth(user_id, *, expired=False):
    expiry = timedelta(minutes=-1) if expired else None
    return {"Authorization": "Bearer " + create_access_token(user_id, expiry)}


def feedback_path(prediction_id):
    return f"/predictions/{prediction_id}/feedback"


@pytest.mark.parametrize(
    "state", [PredictionStatus.COMPLETED, PredictionStatus.NEEDS_REVIEW]
)
def test_owner_feedback_is_immutable_and_distinct_from_result(sqlite_api, state):
    client, sessions = sqlite_api
    with sessions.begin() as db:
        user_id = seed_user(db, "owner", admin=True)
        prediction_id = seed_prediction(db, user_id, state)
    headers = auth(user_id)
    path = feedback_path(prediction_id)
    detail_path = f"/predictions/{prediction_id}"
    original_result = client.get(detail_path, headers=headers)
    assert original_result.status_code == 200
    empty = client.get(path, headers=headers)
    assert empty.status_code == 200
    assert empty.json() is None
    assert empty.headers["Cache-Control"] == "no-store"

    saved = client.put(path, headers=headers, json={"label": "anomalous"})
    assert saved.status_code == 200
    assert saved.headers["Cache-Control"] == "no-store"
    result = saved.json()
    assert set(result) == {"prediction_id", "label", "submitted_at"}
    assert result["prediction_id"] == prediction_id
    assert result["label"] == "anomalous"
    assert datetime.fromisoformat(result["submitted_at"]).tzinfo is None
    retry = client.put(path, headers=headers, json={"label": "anomalous"})
    assert retry.status_code == 200
    assert retry.json() == result
    conflict = client.put(path, headers=headers, json={"label": "normal"})
    assert conflict.status_code == 409
    assert client.get(path, headers=headers).json() == result
    assert client.get(detail_path, headers=headers).json() == original_result.json()

    with sessions() as db:
        job = db.get_one(Prediction, prediction_id)
        assert job.selected_model_version == "fixture-feedback-version"
        assert job.selected_package_id == PACKAGE
        assert job.selected_package_manifest_sha256 == "sha256:" + "a" * 64
        assert db.get_one(PredictionFeedback, prediction_id).label == "anomalous"


@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_feedback_has_exact_owner_and_active_session_boundary(sqlite_api, method):
    client, sessions = sqlite_api
    with sessions.begin() as db:
        owner_id = seed_user(db, "owner")
        other_id = seed_user(db, "other")
        admin_id = seed_user(db, "administrator", admin=True)
        inactive_id = seed_user(db, "inactive", active=False)
        job_id = seed_prediction(db, owner_id)
        inactive_job_id = seed_prediction(db, inactive_id)
        db.add(
            PredictionFeedback(prediction_id=job_id, label="normal", submitted_at=NOW)
        )
    body = {"json": {"label": "anomalous"}} if method == "PUT" else {}
    path = feedback_path(job_id)
    absent = client.request(
        method, feedback_path(job_id + 100), headers=auth(owner_id), **body
    )
    assert absent.status_code == 404
    for user_id in (other_id, admin_id):
        denied = client.request(method, path, headers=auth(user_id), **body)
        assert denied.status_code == absent.status_code
        assert denied.json() == absent.json()
    assert (
        client.get(f"/predictions/{job_id}", headers=auth(admin_id)).status_code == 200
    )
    assert client.request(method, path, **body).status_code == 401
    assert (
        client.request(
            method, path, headers=auth(owner_id, expired=True), **body
        ).status_code
        == 401
    )
    assert (
        client.request(
            method, feedback_path(inactive_job_id), headers=auth(inactive_id), **body
        ).status_code
        == 403
    )
    with sessions() as db:
        assert db.get_one(PredictionFeedback, job_id).label == "normal"
        assert db.get(PredictionFeedback, inactive_job_id) is None


@pytest.mark.parametrize(
    "state",
    [PredictionStatus.QUEUED, PredictionStatus.PROCESSING, PredictionStatus.FAILED],
)
def test_feedback_requires_successful_result(sqlite_api, state):
    client, sessions = sqlite_api
    with sessions.begin() as db:
        owner_id = seed_user(db, "owner")
        job_id = seed_prediction(db, owner_id, state)
    assert client.get(feedback_path(job_id), headers=auth(owner_id)).status_code == 409
    assert (
        client.put(
            feedback_path(job_id), headers=auth(owner_id), json={"label": "normal"}
        ).status_code
        == 409
    )
    with sessions() as db:
        assert db.get(PredictionFeedback, job_id) is None


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"label": "Normal"},
        {"label": None},
        {"label": 1},
        {"label": "normal", "user_id": 1},
    ],
)
def test_feedback_rejects_invalid_submissions(sqlite_api, body):
    client, sessions = sqlite_api
    with sessions.begin() as db:
        owner_id = seed_user(db, "owner")
        job_id = seed_prediction(db, owner_id)
    assert (
        client.put(feedback_path(job_id), headers=auth(owner_id), json=body).status_code
        == 422
    )
    with sessions() as db:
        assert db.get(PredictionFeedback, job_id) is None


def test_feedback_db_failure_rolls_back_and_has_safe_responses(sqlite_api, monkeypatch):
    client, sessions = sqlite_api
    with sessions.begin() as db:
        owner_id = seed_user(db, "owner")
        job_id = seed_prediction(db, owner_id)
    path = feedback_path(job_id)
    headers = auth(owner_id)

    def fail_with_internal_details(*args, **kwargs):
        raise sa.exc.OperationalError(
            "internal statement", {}, Exception("private error")
        )

    for method, operation, body in (
        ("GET", "scalar", {}),
        ("PUT", "commit", {"json": {"label": "normal"}}),
    ):
        with monkeypatch.context() as patch:
            patch.setattr(sessions.class_, operation, fail_with_internal_details)
            response = client.request(method, path, headers=headers, **body)
        assert response.status_code == 503
        assert response.json() == UNAVAILABLE
        assert response.headers["Cache-Control"] == "no-store"
        with sessions() as db:
            assert db.get(PredictionFeedback, job_id) is None
    assert (
        client.put(path, headers=headers, json={"label": "normal"}).status_code == 200
    )


@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_feedback_user_lookup_failure_is_safe_and_cleans_up_session(
    sqlite_api, monkeypatch, method
):
    client, sessions = sqlite_api
    with sessions.begin() as db:
        owner_id = seed_user(db, "owner")
        job_id = seed_prediction(db, owner_id)
    path = feedback_path(job_id)
    headers = auth(owner_id)
    real_get = sessions.class_.get
    bind = sessions.kw["bind"]
    rolled_back = []

    def fail_current_user_lookup(db, entity, ident, *args, **kwargs):
        if entity is User:
            db.execute(sa.text("SELECT id FROM synthetic_unavailable_user_table"))
        return real_get(db, entity, ident, *args, **kwargs)

    def record_rollback(connection):
        rolled_back.append(connection)

    sa.event.listen(bind, "rollback", record_rollback)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(sessions.class_, "get", fail_current_user_lookup)
            body = {"json": {"label": "normal"}} if method == "PUT" else {}
            response = client.request(method, path, headers=headers, **body)
        assert response.status_code == 503
        assert response.json() == UNAVAILABLE
        assert response.headers["Cache-Control"] == "no-store"
        assert len(rolled_back) == 1
        assert rolled_back[0].closed
    finally:
        sa.event.remove(bind, "rollback", record_rollback)

    recovered = client.get(path, headers=headers)
    assert recovered.status_code == 200
    assert recovered.json() is None
    assert (
        client.put(path, headers=headers, json={"label": "normal"}).status_code == 200
    )


def test_sqlite_application_enforces_feedback_parent_across_connections(sqlite_api):
    client, sessions = sqlite_api
    with sessions.begin() as db:
        original_owner = seed_user(db, "original-owner")
        later_owner = seed_user(db, "later-owner")
        job_id = seed_prediction(db, original_owner)
    path = feedback_path(job_id)
    original_headers = auth(original_owner)
    assert (
        client.put(path, headers=original_headers, json={"label": "normal"}).status_code
        == 200
    )

    engine = sessions.kw["bind"]
    with engine.connect() as first, engine.connect() as second:
        assert (
            first.connection.driver_connection
            is not second.connection.driver_connection
        )
        for connection in (first, second):
            with pytest.raises(
                sa.exc.IntegrityError, match="FOREIGN KEY"
            ), connection.begin():
                connection.execute(
                    sa.insert(PredictionFeedback).values(
                        prediction_id=job_id + 100, label="anomalous", submitted_at=NOW
                    )
                )
        with first.begin():
            first.execute(sa.delete(Prediction).where(Prediction.id == job_id))
        assert (
            second.scalar(sa.select(sa.func.count()).select_from(PredictionFeedback))
            == 0
        )

    with sessions.begin() as db:
        assert seed_prediction(db, later_owner) == job_id
    assert client.get(path, headers=original_headers).status_code == 404
    fresh = client.get(path, headers=auth(later_owner))
    assert fresh.status_code == 200
    assert fresh.json() is None


@pytest.mark.w7_production_gate
@pytest.mark.postgres_integration
@pytest.mark.skipif(
    not os.environ.get("VDDAI_TEST_POSTGRES_DATABASE_URL"),
    reason="VDDAI_TEST_POSTGRES_DATABASE_URL is not configured.",
)
@pytest.mark.parametrize("labels", [("normal", "normal"), ("normal", "anomalous")])
def test_concurrent_postgres_feedback_writes_have_one_immutable_winner(
    postgres_engine, monkeypatch, labels
):
    with feedback_api(postgres_engine, monkeypatch) as (client, sessions):
        with sessions.begin() as db:
            owner_id = seed_user(db, "owner")
            job_id = seed_prediction(db, owner_id)
        gate = Barrier(2, timeout=10)

        @sa.event.listens_for(sessions.class_, "do_orm_execute")
        def synchronize_inserts(execution):
            if execution.is_insert:
                gate.wait()

        try:
            path = feedback_path(job_id)
            headers = auth(owner_id)

            def put(label):
                return client.put(path, headers=headers, json={"label": label})

            with ThreadPoolExecutor(max_workers=2) as executor:
                responses = list(executor.map(put, labels))
            stored = client.get(path, headers=headers).json()
            assert stored["label"] in labels
            for response, label in zip(responses, labels, strict=True):
                if label == stored["label"]:
                    assert response.status_code == 200
                    assert response.json() == stored
                else:
                    assert response.status_code == 409
            with sessions() as db:
                assert (
                    db.scalar(
                        sa.select(sa.func.count()).select_from(PredictionFeedback)
                    )
                    == 1
                )
        finally:
            sa.event.remove(sessions.class_, "do_orm_execute", synchronize_inserts)


def test_feedback_migration_preserves_prediction_and_refuses_populated_downgrade(
    migration_database,
):
    config, engine = migration_database
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO predictions (id, status) VALUES (9, 'completed')"
        )
    command.upgrade(config, "20261201_05")
    with engine.begin() as connection:
        original = connection.exec_driver_sql("SELECT * FROM predictions").one()
    command.upgrade(config, "head")
    command.downgrade(config, "20261201_05")
    assert not sa.inspect(engine).has_table("prediction_feedback")
    command.upgrade(config, "head")

    insert = sa.text(
        "INSERT INTO prediction_feedback (prediction_id, label, submitted_at) "
        "VALUES (:job, :label, :submitted)"
    ).bindparams(sa.bindparam("submitted", type_=sa.DateTime()))
    for job, label in ((9, "unknown"), (100, "normal")):
        with pytest.raises(sa.exc.IntegrityError):
            with engine.begin() as connection:
                if connection.dialect.name == "sqlite":
                    connection.exec_driver_sql("PRAGMA foreign_keys=ON")
                connection.execute(
                    insert, {"job": job, "label": label, "submitted": NOW}
                )
    with engine.begin() as connection:
        connection.execute(insert, {"job": 9, "label": "normal", "submitted": NOW})
    with pytest.raises(RuntimeError, match="downgrade would discard"):
        command.downgrade(config, "20261201_05")
    with engine.begin() as connection:
        if connection.dialect.name == "sqlite":
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        assert (
            connection.exec_driver_sql(
                "SELECT version_num FROM alembic_version"
            ).scalar_one()
            == "20261204_06"
        )
        assert connection.exec_driver_sql("SELECT * FROM predictions").one() == original
        assert (
            connection.exec_driver_sql(
                "SELECT label FROM prediction_feedback"
            ).scalar_one()
            == "normal"
        )
        connection.exec_driver_sql("DELETE FROM predictions WHERE id = 9")
        assert (
            connection.exec_driver_sql(
                "SELECT COUNT(*) FROM prediction_feedback"
            ).scalar_one()
            == 0
        )
