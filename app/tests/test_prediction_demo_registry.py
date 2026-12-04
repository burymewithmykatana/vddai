import sqlite3
from contextlib import closing

import pytest

from app.contracts.model_registry import ModelStage
from app.models.prediction_admission import PredictionAdmissionControl
from app.services.promoted_model_resolver import (
    PromotedModelResolutionError,
    PromotedModelResolver,
)
from app.services.registry_maintenance import pause_admission, resume_admission
from app.services.registry_v2 import RegistryV2
from app.tests.test_model_registry import CRITERIA
from app.tests.test_multi_model_serving import _png, environment  # noqa: F401


def test_operator_can_install_first_default(environment, tmp_path):
    db, _, (candidate, _), registry = environment
    with closing(sqlite3.connect(registry.database_path)) as connection, connection:
        connection.execute(
            "UPDATE registry_defaults SET active_version = NULL, rollback_version = NULL "
            "WHERE environment = 'production'"
        )
    resolver = PromotedModelResolver(registry.database_path, repository_root=tmp_path)
    with pytest.raises(PromotedModelResolutionError, match="no default"):
        resolver.resolve_for_admission(ModelStage.PRODUCTION, candidate.model_version)

    pause_admission(db, reason="fixture")
    RegistryV2(registry.database_path, repository_root=tmp_path).set_default(
        db,
        environment=ModelStage.PRODUCTION,
        model_version=candidate.model_version,
        actor="fixture",
        reason="select first default",
        criteria=CRITERIA,
        smoke_image=_png(),
    )
    db.commit()

    selection = resolver.resolve_for_admission(ModelStage.PRODUCTION)
    assert selection.model_version == candidate.model_version
    assert selection.package_id == candidate.package_id
    assert selection.package_manifest_sha256 == candidate.package_manifest_sha256


@pytest.mark.parametrize("empty", [False, True], ids=["approved", "empty"])
def test_operator_resume_validates_registry_without_a_default(
    environment, monkeypatch, tmp_path, empty
):
    db, _, candidates, registry = environment
    with closing(sqlite3.connect(registry.database_path)) as connection, connection:
        connection.execute(
            "UPDATE registry_defaults SET active_version = NULL, rollback_version = NULL "
            "WHERE environment = 'production'"
        )
        if empty:
            connection.execute(
                "DELETE FROM registry_approved_versions WHERE environment = 'production'"
            )

    validated = []
    monkeypatch.setattr(
        "app.services.model_package_loader.load_promoted_model_package",
        lambda selection: validated.append(selection.model_version),
    )
    pause_admission(db, reason="fixture")
    resume_admission(db, registry_path=registry.database_path, repository_root=tmp_path)

    assert not db.get(PredictionAdmissionControl, 1).maintenance_paused
    assert sorted(validated) == sorted(
        [candidate.model_version for candidate in candidates] * (1 if empty else 2)
    )
