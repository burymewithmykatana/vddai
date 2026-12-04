"""Disposable loopback API and worker fixture for the prediction demo browser test."""

from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, Thread
from typing import Literal
import os
import socket
import sqlite3
import sys


def serve(root: Path) -> None:
    if not root.is_dir() or any(root.iterdir()):
        raise RuntimeError(
            "The browser fixture requires an empty disposable directory."
        )
    os.environ.update(
        ENVIRONMENT="test",
        DATABASE_URL=f"sqlite:///{(root / 'accounts.db').as_posix()}",
        JWT_SECRET_KEY="disposable-prediction-browser-fixture-key",
        METRICS_ENABLED="false",
        MAX_IMAGE_SIZE_MB="1",
        IMAGE_STORAGE_ROOT=str(root / "uploads"),
        WORKER_MAX_ATTEMPTS="1",
    )

    import pytest
    import uvicorn

    from app.core.security import create_access_token
    from app.db.session import SessionLocal
    from app.main import app
    from app.models.prediction import Prediction, PredictionStatus
    from app.models.user import User
    from app.services.image_storage_service import (
        StoredImageNotFoundError,
        image_storage_service,
    )
    from app.tests.test_multi_model_serving import environment
    from app.workers.prediction_worker import process_next_prediction

    with pytest.MonkeyPatch.context() as patch:
        fixture = environment.__wrapped__(root, patch)
        _, _, (first, second), registry = next(fixture)

        @app.post("/__fixture/default/{state}")
        def update_registry(state: Literal["unset", "first", "second", "second-only"]):
            active = {
                "unset": None,
                "first": first.model_version,
                "second": second.model_version,
                "second-only": second.model_version,
            }[state]
            with closing(sqlite3.connect(registry.database_path)) as connection:
                with connection:
                    connection.execute(
                        "UPDATE registry_defaults SET active_version = ?, rollback_version = NULL "
                        "WHERE environment = 'production'",
                        (active,),
                    )
                    if state == "second-only":
                        connection.execute(
                            "DELETE FROM registry_approved_versions "
                            "WHERE environment = 'production' AND model_version != ?",
                            (active,),
                        )
            return {"default": active}

        @app.post("/__fixture/account/{user_id}/{state}")
        def update_account(user_id: int, state: Literal["admin", "inactive"]):
            with SessionLocal() as session:
                user = session.get(User, user_id)
                assert user is not None
                if state == "admin":
                    user.is_admin = True
                else:
                    user.is_active = False
                session.commit()

        @app.post("/__fixture/expired-token/{user_id}")
        def expired_token(user_id: int):
            return {"access_token": create_access_token(user_id, timedelta(minutes=-1))}

        @app.post("/__fixture/review/{prediction_id}")
        def mark_needs_review(prediction_id: int):
            with SessionLocal() as session:
                prediction = session.get(Prediction, prediction_id)
                assert prediction is not None
                assert prediction.status == PredictionStatus.COMPLETED
                prediction.status = PredictionStatus.NEEDS_REVIEW
                session.commit()

        @app.post("/__fixture/history/{user_id}")
        def seed_history_page(user_id: int):
            now = datetime.now(UTC).replace(tzinfo=None)
            with SessionLocal() as session:
                for index in range(20):
                    prediction = Prediction(
                        user_id=user_id,
                        image_object_key=f"predictions/history-fixture-{index}.png",
                        image_format="PNG",
                        image_width=16,
                        image_height=16,
                        status=PredictionStatus.QUEUED,
                        created_at=now,
                    )
                    attempt = prediction.start_processing(
                        at=now, lease_expires_at=now + timedelta(seconds=1)
                    )
                    prediction.fail(
                        expected_attempt=attempt,
                        error_message="synthetic history fixture",
                        at=now,
                    )
                    session.add(prediction)
                session.commit()

        worker = None
        release = Event()

        @app.post("/__fixture/worker/start")
        def start_worker(fail: bool = False):
            nonlocal worker
            assert worker is None or not worker.is_alive()
            started = Event()
            release.clear()

            class GatedStorage:
                def read(self, object_key):
                    started.set()
                    if not release.wait(20) or fail:
                        raise StoredImageNotFoundError("synthetic fixture failure")
                    return image_storage_service.read(object_key)

            def run_worker():
                with SessionLocal() as session:
                    process_next_prediction(session, storage_service=GatedStorage())

            worker = Thread(target=run_worker, daemon=True)
            worker.start()
            assert started.wait(10), "Worker did not claim the fixture job."

        @app.post("/__fixture/worker/finish")
        def finish_worker():
            assert worker is not None
            release.set()
            worker.join(10)
            assert not worker.is_alive()

        update_registry("first")
        try:
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]
                (root / "origin.txt").write_text(f"http://127.0.0.1:{port}")
                uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(
                    sockets=[listener]
                )
        finally:
            release.set()
            fixture.close()


if __name__ == "__main__":
    serve(Path(sys.argv[1]).resolve(strict=True))
