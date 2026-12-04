from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.contracts.inference import PredictionLabel


class PredictionFeedbackSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: PredictionLabel


class PredictionFeedbackRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    prediction_id: int
    label: PredictionLabel
    submitted_at: datetime
