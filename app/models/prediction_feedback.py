from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.contracts.inference import PredictionLabel
from app.db.base import Base


class PredictionFeedback(Base):
    __tablename__ = "prediction_feedback"
    __table_args__ = (
        CheckConstraint(
            f"label IN ('{PredictionLabel.NORMAL.value}', '{PredictionLabel.ANOMALOUS.value}')",
            name="ck_prediction_feedback_label",
        ),
    )

    prediction_id: Mapped[int] = mapped_column(
        ForeignKey("predictions.id", ondelete="CASCADE"), primary_key=True
    )
    label: Mapped[str] = mapped_column(String(9), nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(), nullable=False)
