"""Pin model selection at admission and add a maintenance pause.

Revision ID: 20261201_05
Revises: 20260821_04
"""

from collections.abc import Sequence
from datetime import UTC, datetime
import json
import sqlite3
from pathlib import Path

import sqlalchemy as sa
from alembic import op

from app.db.prediction_pin_v1 import (
    install_prediction_pin_guard,
    remove_prediction_pin_guard,
)

revision: str = "20261201_05"
down_revision: str | None = "20260821_04"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _require_no_outstanding(bind: sa.Connection) -> None:
    if bind.execute(
        sa.text(
            "SELECT 1 FROM predictions WHERE status IN ('queued', 'processing') LIMIT 1"
        )
    ).first():
        raise RuntimeError("Outstanding predictions must settle before migration.")


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if not {"predictions", "prediction_admission_control"}.issubset(tables):
        return
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text("LOCK TABLE predictions IN ACCESS EXCLUSIVE MODE"))
    _require_no_outstanding(bind)
    with op.batch_alter_table("predictions") as batch:
        batch.add_column(sa.Column("selected_model_version", sa.String(100)))
        batch.add_column(sa.Column("selected_package_id", sa.String(100)))
        batch.add_column(sa.Column("selected_package_manifest_sha256", sa.String(71)))
        batch.create_check_constraint(
            "ck_predictions_selected_package_complete",
            "(selected_model_version IS NULL AND selected_package_id IS NULL AND selected_package_manifest_sha256 IS NULL) OR "
            "(selected_model_version IS NOT NULL AND selected_package_id IS NOT NULL AND selected_package_manifest_sha256 IS NOT NULL)",
        )
    install_prediction_pin_guard(bind)
    with op.batch_alter_table("prediction_admission_control") as batch:
        batch.add_column(
            sa.Column(
                "maintenance_paused",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch.add_column(sa.Column("maintenance_reason", sa.String(64)))
        batch.add_column(sa.Column("maintenance_paused_at", sa.DateTime()))
    bind.execute(
        sa.text(
            "UPDATE prediction_admission_control SET maintenance_paused = :paused, "
            "maintenance_reason = :reason, maintenance_paused_at = :paused_at WHERE id = 1"
        ),
        {
            "paused": True,
            "reason": "schema_migration",
            "paused_at": datetime.now(UTC).replace(tzinfo=None),
        },
    )


def _compatible_candidates() -> dict[str, tuple[str, str]]:
    # A downgrade cannot prove safety without the actual registry snapshot.
    from app.core.config import settings

    path = Path(settings.MODEL_REGISTRY_PATH).resolve()
    if not path.is_file():
        raise RuntimeError(
            "Registry is unavailable; downgrade cannot establish compatibility."
        )
    connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=1)
    connection.row_factory = sqlite3.Row
    try:
        metadata = connection.execute(
            "SELECT schema_version FROM registry_metadata WHERE singleton = 1"
        ).fetchone()
        if metadata is None or metadata["schema_version"] not in (
            "vddai.model_registry.v1",
            "vddai.model_registry.v2",
        ):
            raise RuntimeError("Registry schema is incompatible with downgrade.")
        if metadata["schema_version"] == "vddai.model_registry.v2":
            if connection.execute(
                "SELECT 1 FROM registry_approved_versions WHERE slot = 2 LIMIT 1"
            ).fetchone():
                raise RuntimeError("Second registry slot prevents downgrade.")
            mismatch = connection.execute(
                "SELECT 1 FROM registry_defaults d JOIN registry_environments e ON d.environment=e.environment "
                "LEFT JOIN registry_approved_versions a ON a.environment=d.environment AND a.slot=1 "
                "CROSS JOIN registry_environments p "
                "WHERE p.environment='production' AND (d.active_version IS NOT p.active_version OR d.rollback_version IS NOT e.rollback_version "
                "OR COALESCE(p.active_version, e.active_version, e.rollback_version) IS NOT a.model_version "
                "OR (e.active_version IS NOT NULL AND e.active_version IS NOT a.model_version) "
                "OR (e.rollback_version IS NOT NULL AND e.rollback_version IS NOT a.model_version)) LIMIT 1"
            ).fetchone()
            if (
                mismatch
                or connection.execute(
                    "SELECT COUNT(*) FROM registry_defaults"
                ).fetchone()[0]
                != 2
            ):
                raise RuntimeError("Registry defaults cannot be represented by v1.")
        result = {}
        query = (
            "SELECT c.model_version, c.package_id, c.metadata_json, m.metadata_json AS metadata_v2 "
            "FROM model_candidates c LEFT JOIN registry_candidate_metadata_v2 m ON m.model_version=c.model_version"
            if metadata["schema_version"] == "vddai.model_registry.v2"
            else "SELECT model_version, package_id, metadata_json, NULL AS metadata_v2 FROM model_candidates"
        )
        for row in connection.execute(query):
            record = json.loads(row["metadata_json"])
            if (
                record.get("schema_version") != "vddai.model_registry.v1"
                or record.get("model_version") != row["model_version"]
                or record.get("package_id") != row["package_id"]
            ):
                raise RuntimeError("Registry contains a v2-only candidate.")
            if metadata["schema_version"] == "vddai.model_registry.v2":
                versioned = json.loads(row["metadata_v2"])
                if (
                    versioned.pop("schema_version", None) != "vddai.model_registry.v2"
                    or versioned.pop("model_family", None) != "resnet18_knn"
                    or versioned
                    != {
                        key: value
                        for key, value in record.items()
                        if key != "schema_version"
                    }
                ):
                    raise RuntimeError(
                        "Registry candidate metadata cannot be represented by v1."
                    )
            result[row["model_version"]] = (
                row["package_id"],
                record["package_manifest_sha256"],
            )
        return result
    except (sqlite3.Error, KeyError, ValueError, TypeError) as exc:
        raise RuntimeError(
            "Registry cannot establish downgrade compatibility."
        ) from exc
    finally:
        connection.close()


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if not {"predictions", "prediction_admission_control"}.issubset(tables):
        return
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text("LOCK TABLE predictions IN ACCESS EXCLUSIVE MODE"))
    _require_no_outstanding(bind)
    candidates = _compatible_candidates()
    for row in bind.execute(
        sa.text(
            "SELECT selected_model_version, selected_package_id, selected_package_manifest_sha256, model_lineage FROM predictions"
        )
    ).mappings():
        lineage = row["model_lineage"]
        if isinstance(lineage, str):
            lineage = json.loads(lineage)
        if lineage is not None and (
            not isinstance(lineage, dict)
            or lineage.get("schema_version") != "vddai.inference_package.v1"
        ):
            raise RuntimeError("Prediction lineage is incompatible with downgrade.")
        version = row["selected_model_version"]
        if version is not None and candidates.get(version) != (
            row["selected_package_id"],
            row["selected_package_manifest_sha256"],
        ):
            raise RuntimeError("Prediction selection is incompatible with downgrade.")
    remove_prediction_pin_guard(bind)
    with op.batch_alter_table("predictions") as batch:
        batch.drop_constraint("ck_predictions_selected_package_complete", type_="check")
        batch.drop_column("selected_model_version")
        batch.drop_column("selected_package_id")
        batch.drop_column("selected_package_manifest_sha256")
    with op.batch_alter_table("prediction_admission_control") as batch:
        batch.drop_column("maintenance_paused")
        batch.drop_column("maintenance_reason")
        batch.drop_column("maintenance_paused_at")
