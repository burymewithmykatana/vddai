from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.core.logging import guard_service_startup, setup_logging

with guard_service_startup("api"):
    from app.api.request_logging import RequestLoggingMiddleware
    from app.api.routes import (
        auth,
        demo,
        health,
        models,
        prediction,
        prediction_feedback,
    )
    from app.core.config import settings
    from app.db.init_db import init_db
    from app.db.session import SessionLocal
    from app.services.metrics_service import ApiMetrics, serve_metrics


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging(api=True)
    init_db()
    with serve_metrics(settings, "api", lambda: ApiMetrics(SessionLocal)) as metrics:
        app.state.api_metrics = metrics
        try:
            yield
        finally:
            app.state.api_metrics = None


app = FastAPI(
    title=settings.PROJECT_NAME,
    version="0.1.0",
    description="Visual Defect Detection AI backend made for upcoming awesome projects, summer 2026.",
    lifespan=lifespan,
)
app.add_middleware(RequestLoggingMiddleware)


@app.get("/", tags=["root"])
def root():
    return {
        "message": "visual defect AI backend is running.",
        "docs": "/docs",
    }


app.include_router(health.router)
app.include_router(auth.router)
app.include_router(prediction.router)
app.include_router(prediction_feedback.router)
app.include_router(models.router)
app.include_router(demo.router)
app.mount(
    "/demo/assets",
    StaticFiles(directory=demo.DEMO_DIRECTORY / "assets"),
    name="demo-assets",
)
