from pathlib import Path

from scripts import run_immutable_compose

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def test_production_dockerfile_builds_a_minimal_runtime_stage() -> None:
    dockerfile = (REPOSITORY_ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert "FROM ${PYTHON_BUILDER_IMAGE} AS builder" in dockerfile
    assert "FROM ${PYTHON_RUNTIME_IMAGE} AS runtime" in dockerfile
    assert "python:3.14.10-trixie@sha256:" in dockerfile
    assert "python:3.14.10-slim-trixie@sha256:" in dockerfile
    assert "--network=none --mount=type=bind,source=deploy/app-image" in dockerfile
    assert "--no-deps --no-index /wheelhouse/pillow-13.0.0-" in dockerfile
    assert "COPY --from=builder /opt/venv /opt/venv" in dockerfile
    assert "COPY app ./app" in dockerfile
    assert "COPY ml ./ml" in dockerfile
    assert "COPY alembic ./alembic" in dockerfile
    assert "COPY alembic.ini ./" in dockerfile
    assert "COPY . ." not in dockerfile
    assert "org.opencontainers.image.revision" in dockerfile


def test_release_recipe_pins_both_zstandard_dependencies() -> None:
    dockerfile = (REPOSITORY_ROOT / "Dockerfile").read_text(encoding="utf-8")
    recipe = REPOSITORY_ROOT / "deploy" / "app-image"
    pillow_build = (recipe / "build-pillow.sh").read_text(encoding="utf-8")
    pillow_sources = (recipe / "pillow-sources.lock").read_text(encoding="utf-8")

    assert "libzstd_version='1.5.7+dfsg-1+deb13u1'" in dockerfile
    assert '"libzstd1=$libzstd_version"' in dockerfile
    assert '/"zstd": "1.5.7"/"zstd": "1.6.0"/' in pillow_build
    assert "codecs/zstd-1.6.0.tar.gz" in pillow_sources


def test_docker_context_excludes_development_and_runtime_state() -> None:
    ignored = set(
        (REPOSITORY_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    )

    assert {
        "app/tests",
        "docs",
        "scripts/*",
        "!scripts/registry_maintenance.py",
        "artifacts",
        "uploads",
    } <= ignored


def test_immutable_compose_uses_one_image_without_source_substitution() -> None:
    assert not (REPOSITORY_ROOT / "docker-compose.immutable.yaml").exists()
    image_reference = "ghcr.io/burymewithmykatana/vddai@sha256:" + "a" * 64
    artifacts_path = "D:/runtime-artifacts"
    compose = run_immutable_compose.immutable_compose_document(
        image_reference,
        artifacts_path,
    )
    services = compose["services"]
    api = services["api"]
    worker = services["worker"]

    assert api["image"] == worker["image"]
    assert api["image"] == image_reference
    assert "build" not in api
    assert "build" not in worker
    assert api["command"] == (
        'sh -c "alembic upgrade head && exec uvicorn app.main:app --host '
        '0.0.0.0 --port 8000"'
    )
    assert worker["command"] == ["python", "-m", "app.workers.prediction_worker"]
    for service in (api, worker):
        volumes = service["volumes"]
        assert "vddai_uploads:/app/uploads" in volumes
        assert f"{artifacts_path}:/app/artifacts:ro" in volumes
        assert all(".:/app" not in volume for volume in volumes)
