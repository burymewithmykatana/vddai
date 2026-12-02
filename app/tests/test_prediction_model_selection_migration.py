"""Migration checks use only disposable local or explicitly supplied test databases."""

import os
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from app.core.config import settings
from app.services.model_registry import ModelRegistry


@pytest.fixture(params=["sqlite", "postgres"])
def migration_database(request: pytest.FixtureRequest, tmp_path: Path):
    admin = None
    schema = None
    if request.param == "postgres":
        url = os.environ.get("VDDAI_TEST_POSTGRES_DATABASE_URL")
        if not url:
            pytest.skip("VDDAI_TEST_POSTGRES_DATABASE_URL is not configured")
        schema = "vddai_r103_" + uuid4().hex
        admin = sa.create_engine(url)
        with admin.begin() as connection:
            connection.execute(sa.text(f'CREATE SCHEMA "{schema}"'))
        url = (
            sa.engine.make_url(url)
            .update_query_dict({"options": f"-csearch_path={schema}"})
            .render_as_string(hide_password=False)
        )
    else:
        url = f"sqlite:///{(tmp_path / 'migration.db').as_posix()}"
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    command.upgrade(config, "20260821_04")
    engine = sa.create_engine(url)
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "CREATE TABLE predictions (id INTEGER PRIMARY KEY, status VARCHAR(50) NOT NULL, model_lineage JSON)"
            )
        )
        connection.execute(
            sa.text(
                "CREATE TABLE prediction_admission_control (id INTEGER PRIMARY KEY)"
            )
        )
        connection.execute(
            sa.text("INSERT INTO prediction_admission_control (id) VALUES (1)")
        )
    try:
        yield config, engine
    finally:
        engine.dispose()
        if admin is not None:
            with admin.begin() as connection:
                connection.execute(sa.text(f'DROP SCHEMA "{schema}" CASCADE'))
            admin.dispose()


def test_upgrade_refuses_outstanding_and_preserves_terminal_rows(
    migration_database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config, engine = migration_database
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO predictions (id, status) VALUES (1, 'completed'), (2, 'queued')"
            )
        )
    with pytest.raises(RuntimeError, match="settle"):
        command.upgrade(config, "head")
    with engine.begin() as connection:
        connection.execute(
            sa.text("UPDATE predictions SET status = 'failed' WHERE id = 2")
        )
    command.upgrade(config, "head")
    with engine.connect() as connection:
        rows = connection.execute(
            sa.text("SELECT id, selected_model_version FROM predictions ORDER BY id")
        ).all()
        paused = connection.scalar(
            sa.text(
                "SELECT maintenance_paused FROM prediction_admission_control WHERE id = 1"
            )
        )
    assert rows == [(1, None), (2, None)]
    assert paused
    registry = ModelRegistry(tmp_path / "registry.db", repository_root=tmp_path)
    monkeypatch.setattr(settings, "MODEL_REGISTRY_PATH", str(registry.database_path))
    command.downgrade(config, "20260821_04")
    with engine.connect() as connection:
        assert connection.scalar(sa.text("SELECT COUNT(*) FROM predictions")) == 2


def test_downgrade_rejects_patchcore_history_and_partial_selection(
    migration_database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config, engine = migration_database
    command.upgrade(config, "head")
    with pytest.raises(sa.exc.IntegrityError):
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO predictions (id, status, selected_model_version) VALUES (1, 'failed', 'partial')"
                )
            )
    statement = sa.text(
        "INSERT INTO predictions (id, status, model_lineage) VALUES (2, 'completed', :lineage)"
    ).bindparams(sa.bindparam("lineage", type_=sa.JSON))
    with engine.begin() as connection:
        connection.execute(
            statement,
            {"lineage": {"schema_version": "vddai.inference_package.patchcore.v2"}},
        )
    registry = ModelRegistry(tmp_path / "registry.db", repository_root=tmp_path)
    monkeypatch.setattr(settings, "MODEL_REGISTRY_PATH", str(registry.database_path))
    with pytest.raises(RuntimeError, match="lineage"):
        command.downgrade(config, "20260821_04")
    with engine.connect() as connection:
        assert connection.scalar(sa.text("SELECT COUNT(*) FROM predictions")) == 1


def test_bulk_updates_cannot_retarget_or_backfill_admitted_jobs(migration_database):
    config, engine = migration_database
    command.upgrade(config, "head")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO predictions (id,status) VALUES (1,'completed')"
        )
        connection.exec_driver_sql(
            "INSERT INTO predictions (id,status,selected_model_version,selected_package_id,selected_package_manifest_sha256) "
            "VALUES (2,'queued','v','p','h')"
        )
        connection.exec_driver_sql(
            "UPDATE predictions SET status='processing', selected_model_version='v' WHERE id=2"
        )
    for identifier in (1, 2):
        with pytest.raises(sa.exc.IntegrityError, match="immutable"):
            with engine.begin() as connection:
                connection.execute(
                    sa.text(
                        "UPDATE predictions SET selected_model_version='V', selected_package_id='P', "
                        "selected_package_manifest_sha256='H' WHERE id=:id"
                    ),
                    {"id": identifier},
                )
    with engine.connect() as connection:
        assert connection.exec_driver_sql(
            "SELECT selected_model_version, selected_package_id, selected_package_manifest_sha256 "
            "FROM predictions ORDER BY id"
        ).all() == [(None, None, None), ("v", "p", "h")]
