import sqlite3
from contextlib import closing
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
from app.contracts.model_registry import ModelStage
from app.core.config import settings
from app.core.security import create_access_token
from app.main import app
from app.models.user import User
from app.services.promoted_model_resolver import PromotedModelResolver
from app.tests.test_multi_model_serving import environment  # noqa: F401


def _bearer(user_id: int, *, expires_delta: timedelta | None = None) -> dict[str, str]:
    token = create_access_token(subject=user_id, expires_delta=expires_delta)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def auth_client(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    User.__table__.create(engine)
    with Session(engine) as db:
        db.add_all(
            [
                User(
                    id=1,
                    email="active@example.com",
                    hashed_password="fixture",
                    is_active=True,
                ),
                User(
                    id=2,
                    email="inactive@example.com",
                    hashed_password="fixture",
                    is_active=False,
                ),
            ]
        )
        db.commit()

    def test_db():
        with Session(engine) as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, test_db)
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "catalog-test-key-" * 3)
    client = TestClient(app)
    try:
        yield client
    finally:
        client.close()
        engine.dispose()


@pytest.mark.parametrize(
    ("user_id", "expected"),
    [(None, 401), (0, 401), (1, 401), (2, 403), (3, 401)],
    ids=["missing", "malformed", "expired", "inactive", "unknown"],
)
def test_catalog_requires_active_bearer_credentials(auth_client, user_id, expected):
    headers = {}
    if user_id == 0:
        headers = {"Authorization": "Bearer invalid"}
    elif user_id is not None:
        expiry = timedelta(seconds=-5) if user_id == 1 else None
        headers = _bearer(user_id, expires_delta=expiry)
    response = auth_client.get("/models", headers=headers)
    assert response.status_code == expected
    assert set(response.json()) == {"detail"}


def _entry(candidate) -> dict[str, str]:
    return {
        "registry_model_version": candidate.model_version,
        "model_family": "resnet18_knn",
        "package_id": candidate.package_id,
        "dataset_category": "tile",
    }


def test_catalog_lists_only_configured_environment_in_slot_order(
    auth_client, environment, monkeypatch
):
    _, _, (first, second), registry = environment
    with closing(sqlite3.connect(registry.database_path)) as conn, conn:
        conn.execute(
            "UPDATE registry_defaults SET rollback_version = NULL, active_version = ? "
            "WHERE environment = 'staging'",
            (first.model_version,),
        )
        conn.execute(
            "UPDATE registry_defaults SET rollback_version = NULL WHERE environment = 'production'"
        )
        conn.execute(
            "DELETE FROM registry_approved_versions WHERE environment = 'production' "
            "AND model_version = ?",
            (first.model_version,),
        )

    headers = _bearer(1)
    production = auth_client.get("/models", headers=headers)
    assert production.status_code == 200
    assert production.headers["cache-control"] == "no-store"
    assert production.json() == {
        "default_registry_version": second.model_version,
        "models": [_entry(second)],
    }

    monkeypatch.setattr(settings, "ENVIRONMENT", "staging")
    staging = auth_client.get("/models", headers=headers)
    assert staging.status_code == 200
    assert staging.json() == {
        "default_registry_version": first.model_version,
        "models": [_entry(second), _entry(first)],
    }


@pytest.mark.parametrize("empty", [False, True], ids=["approved", "empty"])
def test_catalog_represents_unset_default(auth_client, environment, empty):
    _, _, (first, second), registry = environment
    with closing(sqlite3.connect(registry.database_path)) as conn, conn:
        conn.execute(
            "UPDATE registry_defaults SET active_version = NULL, rollback_version = NULL "
            "WHERE environment = 'production'"
        )
        if empty:
            conn.execute(
                "DELETE FROM registry_approved_versions WHERE environment = 'production'"
            )

    response = auth_client.get("/models", headers=_bearer(1))
    assert response.status_code == 200
    assert response.json() == {
        "default_registry_version": None,
        "models": [] if empty else [_entry(second), _entry(first)],
    }


def _assert_catalog_unavailable(response):
    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"detail": "model_catalog_unavailable"}


def test_missing_registry_fails_safely_without_creating_it(
    auth_client, monkeypatch, tmp_path
):
    missing = tmp_path / "missing-registry.sqlite3"
    monkeypatch.setattr(settings, "MODEL_REGISTRY_PATH", str(missing))
    _assert_catalog_unavailable(auth_client.get("/models", headers=_bearer(1)))
    assert not missing.exists()


def test_catalog_rejects_inconsistent_approval(auth_client, environment):
    _, _, _, registry = environment
    with closing(sqlite3.connect(registry.database_path)) as conn, conn:
        conn.execute(
            "UPDATE registry_defaults SET active_version = 'unknown-version' "
            "WHERE environment = 'production'"
        )

    _assert_catalog_unavailable(auth_client.get("/models", headers=_bearer(1)))


def test_bad_catalog_metadata_does_not_prevent_admission_of_other_model(
    auth_client, environment, tmp_path
):
    _, _, (first, second), registry = environment
    with closing(sqlite3.connect(registry.database_path)) as conn, conn:
        conn.execute(
            "UPDATE registry_candidate_metadata_v2 SET metadata_json = 'invalid' "
            "WHERE model_version = ?",
            (first.model_version,),
        )

    _assert_catalog_unavailable(auth_client.get("/models", headers=_bearer(1)))
    resolver = PromotedModelResolver(registry.database_path, repository_root=tmp_path)
    assert (
        resolver.resolve_for_admission(ModelStage.PRODUCTION).model_version
        == second.model_version
    )
