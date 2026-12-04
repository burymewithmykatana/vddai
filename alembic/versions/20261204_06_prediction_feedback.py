"""Persist one owner feedback label per prediction.

Revision ID: 20261204_06
Revises: 20261201_05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261204_06"
down_revision: str | None = "20261201_05"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "prediction_feedback",
        sa.Column(
            "prediction_id",
            sa.Integer(),
            sa.ForeignKey("predictions.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("label", sa.String(length=9), nullable=False),
        sa.Column("submitted_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "label IN ('normal', 'anomalous')", name="ck_prediction_feedback_label"
        ),
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.exec_driver_sql("LOCK TABLE prediction_feedback IN ACCESS EXCLUSIVE MODE")
    elif bind.dialect.name == "sqlite":
        # Reserve the SQLite write transaction before checking for feedback.
        bind.exec_driver_sql("UPDATE prediction_feedback SET label = label WHERE 0")
    if bind.exec_driver_sql("SELECT 1 FROM prediction_feedback LIMIT 1").first():
        raise RuntimeError("Prediction feedback exists; downgrade would discard it.")
    op.drop_table("prediction_feedback")
