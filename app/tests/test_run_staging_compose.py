import json
import os
import shutil
import subprocess
from pathlib import Path
from urllib.parse import quote

import pytest
from alembic.config import Config
from sqlalchemy.dialects.postgresql.psycopg import PGDialect_psycopg
from sqlalchemy.engine import make_url

from scripts import run_staging_compose


def _digest(name: str, character: str) -> str:
    return f"{name}@sha256:{character * 64}"


def _staging_environment(env_file: Path) -> dict[str, str]:
    artifact_root = env_file.parent / "artifacts"
    (artifact_root / "registry").mkdir(parents=True, exist_ok=True)
    return {
        "VDDAI_STAGING_ENV_FILE": str(env_file),
        "VDDAI_STAGING_FQDN": "staging.vddai.example",
        "VDDAI_APPLICATION_IMAGE": _digest("ghcr.io/example/vddai", "a"),
        "VDDAI_ARTIFACTS_PATH": artifact_root.as_posix(),
        "VDDAI_POSTGRES_IMAGE": _digest("docker.io/library/postgres", "b"),
        "VDDAI_REDIS_IMAGE": _digest("docker.io/library/redis", "c"),
        "VDDAI_CADDY_IMAGE": _digest("docker.io/library/caddy", "d"),
    }


def _write_staging_environment(path: Path, *, jwt_secret: str = "safe-secret") -> None:
    path.write_text(
        "\n".join(
            [
                "ENVIRONMENT=staging",
                "POSTGRES_USER=staging_user",
                "POSTGRES_PASSWORD=staging_password",
                "POSTGRES_DB=staging_db",
                "DATABASE_URL=postgresql+psycopg://staging_user:staging_password@postgres:5432/staging_db",
                "REDIS_URL=redis://redis:6379/0",
                f"JWT_SECRET_KEY={jwt_secret}",
                "IMAGE_STORAGE_BACKEND=local",
                "IMAGE_STORAGE_ROOT=uploads",
                "MODEL_REGISTRY_PATH=artifacts/registry/model_registry.sqlite3",
                "MODEL_ARTIFACT_ROOT=.",
            ]
        ),
        encoding="utf-8",
    )


def test_staging_compose_uses_immutable_images_and_internal_dependencies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / "staging.env"
    _write_staging_environment(env_file)
    observed_document: str | None = None

    def fake_run(
        command: list[str], *, check: bool, input: str, text: bool
    ) -> subprocess.CompletedProcess[str]:
        nonlocal observed_document
        assert command == [
            "docker",
            "compose",
            "--project-name",
            "vddai-staging",
            "-f",
            "-",
            "config",
            "--quiet",
        ]
        assert check is False
        assert text is True
        observed_document = input
        return subprocess.CompletedProcess(command, returncode=0)

    monkeypatch.setattr(run_staging_compose.subprocess, "run", fake_run)
    monkeypatch.setattr(
        run_staging_compose,
        "staging_env_file_from_environment",
        lambda _environ: env_file,
    )

    assert (
        run_staging_compose.run_staging_compose(
            ["config", "--quiet"],
            environ={
                **_staging_environment(env_file),
                "VDDAI_STAGING_CANARY_DIR": "unused-with-alerting-disabled",
            },
        )
        == 0
    )
    assert observed_document is not None
    assert '"name": "vddai-staging"' in observed_document
    assert '"image": "ghcr.io/example/vddai@sha256:' in observed_document
    assert '"ports": ["5432:5432"]' not in observed_document
    assert '"ports": ["6379:6379"]' not in observed_document
    assert '"ports": ["80:80", "443:443"]' in observed_document
    document = json.loads(observed_document)
    services = document["services"]
    assert set(services) == {
        "api",
        "worker",
        "maintenance",
        "postgres",
        "redis",
        "caddy",
    }
    assert "configs" not in document and "secrets" not in document
    assert "METRICS_BIND_MODE" not in services["api"]["environment"]
    maintenance = services["maintenance"]
    assert maintenance["read_only"] and maintenance["profiles"] == ["maintenance"]
    assert (
        maintenance["image"] == services["worker"]["image"] == services["api"]["image"]
    )
    assert maintenance["entrypoint"] == ["python", "-m"]
    assert maintenance["restart"] == "no" and "ports" not in maintenance
    assert set(maintenance["depends_on"]) == {"postgres"}
    assert maintenance["volumes"][1]["target"] == "/app/artifacts/registry"
    assert maintenance["volumes"][1]["bind"] == {"create_host_path": False}
    assert maintenance["tmpfs"] == ["/tmp:rw,nosuid,nodev"]
    assert "/app/artifacts:ro" in observed_document
    assert "http://localhost:8000/health/model" in observed_document
    assert ".:/app" not in observed_document


def _alerting_environment(env_file: Path) -> dict[str, str]:
    _write_staging_environment(env_file)
    password_file = env_file.with_name("smtp-password")
    password_file.write_text("test-relay-password\n", encoding="utf-8")
    password_file.chmod(0o600)
    return {
        **_staging_environment(env_file),
        "VDDAI_STAGING_ALERTING": "1",
        "VDDAI_STAGING_SMTP_RELAY": "smtp.example.test:587",
        "VDDAI_STAGING_SMTP_USERNAME": "operator-relay",
        "VDDAI_STAGING_SMTP_FROM": "alerts@example.test",
        "VDDAI_STAGING_SMTP_TO": "operator@example.test",
        "VDDAI_STAGING_SMTP_PASSWORD_FILE": str(password_file),
    }


def test_staging_alerting_keeps_metrics_private_and_credentials_file_backed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    environment = _alerting_environment(tmp_path / "staging.env")
    captured = []

    def fake_run(command, *, input, **_kwargs):
        assert command[-2:] == ["config", "--quiet"]
        assert "test-relay-password" not in input
        captured.append(json.loads(input))
        return subprocess.CompletedProcess(command, returncode=0)

    monkeypatch.setattr(run_staging_compose.subprocess, "run", fake_run)
    assert (
        run_staging_compose.run_staging_compose(
            ["config", "--quiet"], environ=environment
        )
        == 0
    )
    document = captured[0]
    services = document["services"]
    assert {name for name, service in services.items() if "ports" in service} == {
        "caddy"
    }
    for role in ("api", "worker"):
        assert services[role]["image"] == environment["VDDAI_APPLICATION_IMAGE"]
        assert services[role]["environment"]["METRICS_ENABLED"] == "true"
        assert services[role]["environment"]["METRICS_BIND_MODE"] == "container"
    for role in ("prometheus", "alertmanager"):
        assert "@sha256:" in services[role]["image"]
        assert "env_file" not in services[role]
        assert "privileged" not in services[role]
        assert "network_mode" not in services[role]
        assert "depends_on" not in services[role]
    assert "/etc/prometheus/operator-canary" not in json.dumps(services)
    assert "--cluster.listen-address=" in services["alertmanager"]["command"]
    assert not any("smtp" in key.lower() for key in services["api"]["environment"])
    secret = services["alertmanager"]["secrets"][0]
    assert (
        document["secrets"][secret["source"]]["file"]
        == Path(environment["VDDAI_STAGING_SMTP_PASSWORD_FILE"]).as_posix()
    )
    settings = json.loads(document["configs"]["staging_alertmanager"]["content"])
    email = settings["receivers"][0]["email_configs"][0]
    assert email["to"] == environment["VDDAI_STAGING_SMTP_TO"]
    assert email["require_tls"] and email["send_resolved"]
    assert "auth_password" not in email
    assert email["auth_password_file"] == secret["target"]


@pytest.mark.parametrize("has_rule", [False, True])
def test_staging_alert_canary_mount_is_read_only_and_prometheus_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, has_rule: bool
) -> None:
    environment = _alerting_environment(tmp_path / "staging.env")
    canary = tmp_path / "operator-canary"
    canary.mkdir()
    if has_rule:
        (canary / "alert-delivery-test.yml").write_text(
            "groups: []\n", encoding="utf-8"
        )
    environment["VDDAI_STAGING_CANARY_DIR"] = str(canary)
    captured = []

    def fake_run(command, *, input, **_kwargs):
        captured.append(json.loads(input))
        return subprocess.CompletedProcess(command, returncode=0)

    monkeypatch.setattr(run_staging_compose.subprocess, "run", fake_run)
    assert (
        run_staging_compose.run_staging_compose(
            ["config", "--quiet"], environ=environment
        )
        == 0
    )
    services = captured[0]["services"]
    assert {
        "type": "bind",
        "source": canary.resolve().as_posix(),
        "target": "/etc/prometheus/operator-canary",
        "read_only": True,
        "bind": {"create_host_path": False},
    } in services["prometheus"]["volumes"]
    assert "/etc/prometheus/alerts.yml:ro" in json.dumps(services["prometheus"])
    assert "ports" not in services["prometheus"]
    assert all(
        canary.as_posix() not in json.dumps(service)
        for name, service in services.items()
        if name != "prometheus"
    )


@pytest.mark.parametrize(
    "kind", ["relative", "missing", "settings", "artifacts", "mixed"]
)
def test_staging_alert_canary_rejects_unsafe_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    environment = _alerting_environment(tmp_path / "staging.env")
    directory = {
        "relative": Path("relative-path"),
        "missing": tmp_path / "missing",
        "settings": tmp_path,
        "artifacts": tmp_path / "artifacts",
        "mixed": tmp_path / "mixed",
    }[kind]
    if kind == "mixed":
        directory.mkdir()
        (directory / "other.yml").touch()
    environment["VDDAI_STAGING_CANARY_DIR"] = str(directory)
    monkeypatch.setattr(
        run_staging_compose.subprocess,
        "run",
        lambda *_args, **_kwargs: pytest.fail("invalid canary reached Compose"),
    )
    with pytest.raises(
        run_staging_compose.StagingComposeValidationError,
        match="VDDAI_STAGING_CANARY_DIR",
    ):
        run_staging_compose.run_staging_compose(
            ["config", "--quiet"], environ=environment
        )


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("VDDAI_STAGING_ALERTING", "true"),
        ("VDDAI_STAGING_SMTP_RELAY", ""),
        ("VDDAI_STAGING_SMTP_RELAY", "smtp.example.test:65536"),
        ("VDDAI_STAGING_SMTP_RELAY", "smtp.example.test:587\nother"),
        ("VDDAI_STAGING_SMTP_USERNAME", "${SMTP_TOKEN}"),
        ("VDDAI_STAGING_SMTP_FROM", "Operator <alerts@example.test>"),
        ("VDDAI_STAGING_SMTP_TO", "first@example.test,second@example.test"),
        ("VDDAI_STAGING_SMTP_PASSWORD_FILE", "password.txt"),
    ],
)
def test_staging_alerting_rejects_invalid_configuration_before_compose(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: str, value: str
) -> None:
    environment = _alerting_environment(tmp_path / "staging.env")
    environment[key] = value
    monkeypatch.setattr(
        run_staging_compose.subprocess,
        "run",
        lambda *_args, **_kwargs: pytest.fail("invalid input reached Compose"),
    )
    with pytest.raises(run_staging_compose.StagingComposeValidationError, match=key):
        run_staging_compose.run_staging_compose(
            ["config", "--quiet"], environ=environment
        )


@pytest.mark.parametrize(
    "file_kind", ["staging environment", "artifact", "missing", "empty"]
)
def test_staging_alerting_rejects_unsuitable_password_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, file_kind: str
) -> None:
    env_file = tmp_path / "staging.env"
    environment = _alerting_environment(env_file)
    if file_kind == "staging environment":
        key = env_file
    elif file_kind == "artifact":
        key = tmp_path / "artifacts" / "not-a-relay-secret"
        key.write_text("test value", encoding="utf-8")
    else:
        key = tmp_path / "unusable-secret"
        if file_kind == "empty":
            key.touch()
    environment["VDDAI_STAGING_SMTP_PASSWORD_FILE"] = str(key)
    monkeypatch.setattr(
        run_staging_compose.subprocess,
        "run",
        lambda *_args, **_kwargs: pytest.fail("invalid input reached Compose"),
    )
    with pytest.raises(
        run_staging_compose.StagingComposeValidationError, match="SMTP_PASSWORD_FILE"
    ):
        run_staging_compose.run_staging_compose(
            ["config", "--quiet"], environ=environment
        )


@pytest.mark.skipif(os.name != "posix", reason="POSIX file permissions")
def test_staging_alerting_rejects_group_readable_password_file(tmp_path: Path) -> None:
    environment = _alerting_environment(tmp_path / "staging.env")
    Path(environment["VDDAI_STAGING_SMTP_PASSWORD_FILE"]).chmod(0o640)
    with pytest.raises(
        run_staging_compose.StagingComposeValidationError, match="owner-only"
    ):
        run_staging_compose.run_staging_compose(
            ["config", "--quiet"], environ=environment
        )


@pytest.mark.parametrize(
    ("environment_key", "value"),
    [
        ("VDDAI_APPLICATION_IMAGE", "ghcr.io/example/vddai:latest"),
        ("VDDAI_POSTGRES_IMAGE", "postgres:16"),
        ("VDDAI_REDIS_IMAGE", "redis:7"),
        ("VDDAI_CADDY_IMAGE", "caddy:2"),
    ],
)
def test_staging_compose_rejects_mutable_images_before_compose_runs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    environment_key: str,
    value: str,
) -> None:
    env_file = tmp_path / "staging.env"
    _write_staging_environment(env_file)
    environment = _staging_environment(env_file)
    environment[environment_key] = value

    def fail_if_compose_runs(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Compose must not run with a mutable image.")

    monkeypatch.setattr(run_staging_compose.subprocess, "run", fail_if_compose_runs)
    monkeypatch.setattr(
        run_staging_compose,
        "staging_env_file_from_environment",
        lambda _environ: env_file,
    )

    with pytest.raises(
        (
            run_staging_compose.ImmutableComposeValidationError,
            run_staging_compose.StagingComposeValidationError,
        ),
    ):
        run_staging_compose.run_staging_compose(
            ["config", "--quiet"], environ=environment
        )


def test_staging_compose_rejects_template_secret_before_compose_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / "staging.env"
    _write_staging_environment(
        env_file, jwt_secret="replace-with-a-unique-high-entropy-staging-secret"
    )

    def fail_if_compose_runs(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Compose must not run with a template secret.")

    monkeypatch.setattr(run_staging_compose.subprocess, "run", fail_if_compose_runs)
    monkeypatch.setattr(
        run_staging_compose,
        "staging_env_file_from_environment",
        lambda _environ: env_file,
    )

    with pytest.raises(run_staging_compose.StagingComposeValidationError):
        run_staging_compose.run_staging_compose(
            ["config", "--quiet"], environ=_staging_environment(env_file)
        )


def test_staging_compose_requires_an_absolute_artifact_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / "staging.env"
    _write_staging_environment(env_file)
    environment = _staging_environment(env_file)
    environment["VDDAI_ARTIFACTS_PATH"] = "artifacts"

    monkeypatch.setattr(
        run_staging_compose,
        "staging_env_file_from_environment",
        lambda _environ: env_file,
    )

    with pytest.raises(
        run_staging_compose.StagingComposeValidationError,
        match="absolute host path",
    ):
        run_staging_compose.run_staging_compose(
            ["config", "--quiet"], environ=environment
        )


def test_staging_environment_file_must_be_host_managed(tmp_path: Path) -> None:
    repository_root = tmp_path / "repository"
    repository_root.mkdir()
    repository_env_file = repository_root / "staging.env"
    repository_env_file.write_text("ENVIRONMENT=staging\n", encoding="utf-8")
    try:
        with pytest.raises(run_staging_compose.StagingComposeValidationError):
            run_staging_compose.staging_env_file_from_environment(
                {"VDDAI_STAGING_ENV_FILE": str(repository_env_file)},
                repository_root=repository_root,
            )
    finally:
        repository_env_file.unlink()


@pytest.mark.parametrize(
    "jwt_secret",
    [
        "'change-this-secret'",
        '"change-this-secret"',
        "'replace-with-a-unique-high-entropy-staging-secret'",
        "${VDDAI_REVIEW_UNSET_JWT}",
        "$UNSET",
        "",
        "change-this-secret",
        "safe # comment",
        "safe\\nsecret",
        "safe\tsecret",
    ],
)
def test_staging_rejects_unsafe_effective_secrets_before_compose(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, jwt_secret: str
) -> None:
    env_file = tmp_path / "staging.env"
    _write_staging_environment(env_file, jwt_secret=jwt_secret)
    monkeypatch.setattr(
        run_staging_compose,
        "staging_env_file_from_environment",
        lambda _environ: env_file,
    )

    def fail_if_called(*args: object, **kwargs: object) -> None:
        pytest.fail("Invalid settings must not reach Compose")

    monkeypatch.setattr(run_staging_compose.subprocess, "run", fail_if_called)
    with pytest.raises(run_staging_compose.StagingComposeValidationError):
        run_staging_compose.run_staging_compose(
            ["up", "-d"], environ=_staging_environment(env_file)
        )


@pytest.mark.parametrize(
    "database_url",
    [
        "postgresql+psycopg://staging_user:staging_password@postgres:5432/staging_db?host=outside.example",
        "postgresql+psycopg://staging_user:staging_password@postgres:5432/staging_db?hostaddr=192.0.2.1",
        "postgresql+psycopg://staging_user:staging_password@postgres:5432/staging_db?service=outside",
        "postgresql+psycopg://staging_user:staging_password@outside.example:5432/staging_db",
        "postgresql+psycopg://staging_user:staging_password@postgres:5433/staging_db",
        "postgresql+psycopg://staging_user:wrong@postgres:5432/staging_db",
        "postgresql+psycopg://staging_user:staging_password@postgres:5432/other_db",
        "postgresql+psycopg://staging_user:staging_password@postgres:5432/staging_db#fragment",
        "not-a-url",
    ],
)
def test_staging_rejects_noncanonical_database_target_before_compose(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, database_url: str
) -> None:
    env_file = tmp_path / "staging.env"
    _write_staging_environment(env_file)
    lines = env_file.read_text().splitlines()
    env_file.write_text(
        "\n".join(
            f"DATABASE_URL={database_url}" if line.startswith("DATABASE_URL=") else line
            for line in lines
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        run_staging_compose,
        "staging_env_file_from_environment",
        lambda _environ: env_file,
    )

    def fail_if_called(*args: object, **kwargs: object) -> None:
        pytest.fail("Invalid database target must not reach Compose")

    monkeypatch.setattr(run_staging_compose.subprocess, "run", fail_if_called)
    with pytest.raises(run_staging_compose.StagingComposeValidationError):
        run_staging_compose.run_staging_compose(
            ["up", "-d"], environ=_staging_environment(env_file)
        )


def test_staging_rejects_duplicate_settings(tmp_path: Path) -> None:
    env_file = tmp_path / "staging.env"
    _write_staging_environment(env_file)
    with env_file.open("a", encoding="utf-8") as stream:
        stream.write("\nJWT_SECRET_KEY=another-secret\n")
    with pytest.raises(run_staging_compose.StagingComposeValidationError):
        run_staging_compose._parse_env_file(env_file)


@pytest.mark.parametrize("setting", ["PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE"])
def test_staging_rejects_libpq_environment_overrides_before_compose(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, setting: str
) -> None:
    env_file = tmp_path / "staging.env"
    _write_staging_environment(env_file)
    with env_file.open("a", encoding="utf-8") as stream:
        stream.write(f"\n{setting}=outside.example\n")
    monkeypatch.setattr(
        run_staging_compose,
        "staging_env_file_from_environment",
        lambda _environ: env_file,
    )

    def fail_if_called(*args: object, **kwargs: object) -> None:
        pytest.fail("libpq overrides must not reach Compose")

    monkeypatch.setattr(run_staging_compose.subprocess, "run", fail_if_called)
    with pytest.raises(run_staging_compose.StagingComposeValidationError):
        run_staging_compose.run_staging_compose(
            ["up", "-d"], environ=_staging_environment(env_file)
        )


@pytest.mark.parametrize("password", ["'review_password'", "${UNSET_PASSWORD}"])
def test_staging_rejects_nonliteral_postgres_password(
    tmp_path: Path, password: str
) -> None:
    env_file = tmp_path / "staging.env"
    _write_staging_environment(env_file)
    settings = run_staging_compose._parse_env_file(env_file)
    settings["POSTGRES_PASSWORD"] = password
    with pytest.raises(run_staging_compose.StagingComposeValidationError):
        run_staging_compose.validate_staging_settings(settings)


@pytest.mark.skipif(shutil.which("docker") is None, reason="Docker CLI unavailable")
def test_staging_literals_survive_real_compose_render(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / "staging.env"
    _write_staging_environment(env_file, jwt_secret="synthetic-jwt_+/%=:!key")
    settings = run_staging_compose._parse_env_file(env_file)
    settings["METRICS_ENABLED"] = "true"
    monitoring = tmp_path / "artifacts" / "evaluations" / "monitoring"
    monitoring.mkdir(parents=True)
    for key, name in zip(
        run_staging_compose._REFERENCE_SETTINGS,
        ("baseline.json", "patchcore.json"),
        strict=True,
    ):
        (monitoring / name).write_text("{}")
        settings[key] = f"/app/artifacts/evaluations/monitoring/{name}"
    password = "synthetic-Long_Random.123~password"
    settings["POSTGRES_PASSWORD"] = password
    settings["DATABASE_URL"] = (
        "postgresql+psycopg://staging_user:"
        f"{quote(password, safe='')}@postgres:5432/staging_db"
    )
    env_file.write_text(
        "\n".join(f"{key}={value}" for key, value in settings.items()), encoding="utf-8"
    )
    run_staging_compose.validate_staging_settings(settings)
    environment = _staging_environment(env_file)
    document = run_staging_compose.staging_compose_document(
        application_image=environment["VDDAI_APPLICATION_IMAGE"],
        artifacts_path=environment["VDDAI_ARTIFACTS_PATH"],
        environment_file=env_file,
        fqdn=environment["VDDAI_STAGING_FQDN"],
        settings=settings,
        postgres_image=environment["VDDAI_POSTGRES_IMAGE"],
        redis_image=environment["VDDAI_REDIS_IMAGE"],
        caddy_image=environment["VDDAI_CADDY_IMAGE"],
    )
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", "unrelated-project")
    result = subprocess.run(
        [
            "docker",
            "compose",
            "--project-name",
            "vddai-staging",
            "-f",
            "-",
            "config",
            "--format",
            "json",
        ],
        input=json.dumps(document),
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, "Synthetic Compose render failed"
    rendered = json.loads(result.stdout)
    assert rendered["name"] == "vddai-staging"
    for service in ("api", "worker"):
        actual = rendered["services"][service]["environment"]
        for key in (
            "METRICS_ENABLED",
            "JWT_SECRET_KEY",
            "POSTGRES_PASSWORD",
            "DATABASE_URL",
            *run_staging_compose._REFERENCE_SETTINGS,
        ):
            assert actual[key] == settings[key]
        migration_config = Config("alembic.ini")
        assert not migration_config.get_main_option("sqlalchemy.url")
        migration_config.set_main_option("sqlalchemy.url", actual["DATABASE_URL"])
        assert (
            migration_config.get_main_option("sqlalchemy.url")
            == settings["DATABASE_URL"]
        )
        _, connection = PGDialect_psycopg().create_connect_args(
            make_url(actual["DATABASE_URL"])
        )
        assert connection["host"] == "postgres"
        assert connection["port"] == 5432
        assert connection["password"] == password
        assert connection["dbname"] == "staging_db"
    assert (
        rendered["services"]["postgres"]["environment"]["POSTGRES_PASSWORD"] == password
    )


@pytest.mark.parametrize(
    "password",
    [
        "synthetic:p@ss",
        "synthetic%40pass",
        "synthetic/pass",
        "synthetic+pass",
        "synthetic?pass",
        "synthetic=pass",
    ],
)
def test_staging_rejects_passwords_incompatible_with_migration_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, password: str
) -> None:
    env_file = tmp_path / "staging.env"
    _write_staging_environment(env_file)
    settings = run_staging_compose._parse_env_file(env_file)
    settings["POSTGRES_PASSWORD"] = password
    settings["DATABASE_URL"] = (
        "postgresql+psycopg://staging_user:"
        f"{quote(password, safe='')}@postgres:5432/staging_db"
    )
    env_file.write_text(
        "\n".join(f"{key}={value}" for key, value in settings.items()), encoding="utf-8"
    )
    monkeypatch.setattr(
        run_staging_compose,
        "staging_env_file_from_environment",
        lambda _environ: env_file,
    )

    def fail_if_called(*args: object, **kwargs: object) -> None:
        pytest.fail("Unsupported migration credentials must not reach Compose")

    monkeypatch.setattr(run_staging_compose.subprocess, "run", fail_if_called)
    with pytest.raises(run_staging_compose.StagingComposeValidationError):
        run_staging_compose.run_staging_compose(
            ["up", "-d"], environ=_staging_environment(env_file)
        )


@pytest.mark.parametrize(
    "reference",
    [
        "ref.json",
        "/app/artifacts/evaluations/monitoring/../private.json",
        "/app/artifacts/evaluations/monitoring//ref.json",
        "/app/artifacts/evaluations/monitoring/ref.txt",
        "/app/artifacts/evaluations/monitoring/missing.json",
        "/app/artifacts/registry/ref.json",
    ],
)
def test_monitoring_reference_is_an_existing_contained_json(tmp_path, reference):
    (tmp_path / "registry").mkdir()
    with pytest.raises(run_staging_compose.StagingComposeValidationError):
        run_staging_compose._validated_registry_mount(
            tmp_path, {"METRICS_QUALITY_REFERENCE_FILE_2": reference}
        )


@pytest.mark.parametrize(
    "location", ["registry", "registry/member", "evaluations/monitoring"]
)
def test_registry_mount_rejects_escaping_links(tmp_path, location):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "ref.json").write_text("{}")
    root = tmp_path / "artifacts"
    link = root / location
    link.parent.mkdir(parents=True)
    if location != "registry":
        (root / "registry").mkdir(exist_ok=True)
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(outside)],
            check=True,
            capture_output=True,
        )
    settings = {}
    if location == "evaluations/monitoring":
        settings["METRICS_QUALITY_REFERENCE_FILE"] = (
            "/app/artifacts/evaluations/monitoring/ref.json"
        )
    with pytest.raises(run_staging_compose.StagingComposeValidationError):
        run_staging_compose._validated_registry_mount(root, settings)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("METRICS_ENABLED", "unexpected"),
        ("METRICS_BIND_MODE", "container"),
        ("METRICS_WORKER_PORT", "8000"),
        (
            "METRICS_QUALITY_REFERENCE_FILE_3",
            "/app/artifacts/evaluations/monitoring/ref.json",
        ),
    ],
)
def test_staging_keeps_private_metrics_settings_bounded(tmp_path, key, value):
    env_file = tmp_path / "staging.env"
    _write_staging_environment(env_file)
    values = run_staging_compose._parse_env_file(env_file)
    values[key] = value
    with pytest.raises(run_staging_compose.StagingComposeValidationError):
        run_staging_compose.validate_staging_settings(values)
