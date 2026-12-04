from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.routing import APIRoute
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.models.prediction import Prediction, PredictionStatus
from app.models.prediction_feedback import PredictionFeedback
from app.models.user import User
from app.schemas.prediction_feedback import (
    PredictionFeedbackRead,
    PredictionFeedbackSubmission,
)

_NO_STORE = {"Cache-Control": "no-store"}
_UNAVAILABLE = "Prediction feedback is temporarily unavailable. Try again later."
_INSERT_BY_DIALECT = {"postgresql": postgres_insert, "sqlite": sqlite_insert}
_SUCCESSFUL = {PredictionStatus.COMPLETED, PredictionStatus.NEEDS_REVIEW}


def _feedback_unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=_UNAVAILABLE,
        headers=_NO_STORE,
    )


class _FeedbackRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def handle_feedback(request: Request) -> Response:
            try:
                return await handle(request)
            except SQLAlchemyError as exc:
                # Dependency cleanup releases the session even if user lookup fails.
                raise _feedback_unavailable() from exc

        return handle_feedback


router = APIRouter(
    prefix="/predictions", tags=["predictions"], route_class=_FeedbackRoute
)


def _require_eligible_prediction(db: Session, prediction_id: int, user_id: int) -> None:
    state = None
    # Bound identifiers to the database's signed Integer range before binding.
    if -(2**31) <= prediction_id < 2**31:
        state = db.scalar(
            select(Prediction.status).where(
                Prediction.id == prediction_id, Prediction.user_id == user_id
            )
        )
    if state is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Prediction job not found.",
            headers=_NO_STORE,
        )
    if state not in _SUCCESSFUL:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Feedback requires a successful prediction.",
            headers=_NO_STORE,
        )


@router.get("/{prediction_id}/feedback", response_model=PredictionFeedbackRead | None)
def get_prediction_feedback(
    prediction_id: int,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PredictionFeedbackRead | None:
    try:
        _require_eligible_prediction(db, prediction_id, current_user.id)
        feedback = db.get(PredictionFeedback, prediction_id)
    except SQLAlchemyError as exc:
        db.rollback()
        raise _feedback_unavailable() from exc
    response.headers.update(_NO_STORE)
    return PredictionFeedbackRead.model_validate(feedback) if feedback else None


@router.put("/{prediction_id}/feedback", response_model=PredictionFeedbackRead)
def put_prediction_feedback(
    prediction_id: int,
    submission: PredictionFeedbackSubmission,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PredictionFeedbackRead:
    try:
        _require_eligible_prediction(db, prediction_id, current_user.id)
        insert = _INSERT_BY_DIALECT.get(db.get_bind().dialect.name)
        if insert is None:
            raise _feedback_unavailable()
        db.execute(
            insert(PredictionFeedback)
            .values(
                prediction_id=prediction_id,
                label=submission.label.value,
                submitted_at=datetime.now(UTC).replace(tzinfo=None),
            )
            .on_conflict_do_nothing(index_elements=[PredictionFeedback.prediction_id])
        )
        feedback = db.get(PredictionFeedback, prediction_id)
        if feedback is None:
            raise _feedback_unavailable()
        if feedback.label != submission.label.value:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Feedback has already been recorded.",
                headers=_NO_STORE,
            )
        saved = PredictionFeedbackRead.model_validate(feedback)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        raise _feedback_unavailable() from exc
    response.headers.update(_NO_STORE)
    return saved
