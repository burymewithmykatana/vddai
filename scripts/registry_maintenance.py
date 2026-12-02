"""Operator-controlled admission and registry maintenance entry point."""

from __future__ import annotations

import argparse
from pathlib import Path

from app.contracts.model_registry import ModelCandidateV2, ModelStage, PromotionCriteria
from app.core.config import settings
from app.db.session import SessionLocal
from app.services.model_package_loader import ModelPackageLoader
from app.services.promoted_model_resolver import PromotedModelSelection
from app.services.registry_maintenance import pause_admission, resume_admission
from app.services.registry_v2 import RegistryV2
from app.services.registry_v2_migration import (
    downgrade_registry_v1,
    migrate_registry_v2,
)


def main() -> None:
    from app.services.patchcore_cpu import initialize_patchcore_profile

    initialize_patchcore_profile()
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    pause = sub.add_parser("pause")
    pause.add_argument("--reason-code", required=True)
    sub.add_parser("resume")
    migrate = sub.add_parser("migrate")
    migrate.add_argument("--backup", required=True, type=Path)
    migrate.add_argument("--actor", required=True)
    downgrade = sub.add_parser("downgrade-registry")
    downgrade.add_argument("--backup", required=True, type=Path)
    downgrade.add_argument("--actor", required=True)
    downgrade.add_argument("--reason", required=True)
    register = sub.add_parser("register")
    register.add_argument("--candidate-json", required=True, type=Path)
    for action in ("approve", "set-default", "rollback", "retire-rollback", "remove"):
        operation = sub.add_parser(action)
        operation.add_argument(
            "--environment", choices=("staging", "production"), required=True
        )
        operation.add_argument("--model-version", required=True)
        operation.add_argument("--actor", required=True)
        operation.add_argument("--reason", required=True)
        if action not in ("remove", "retire-rollback"):
            operation.add_argument("--criteria-json", required=True, type=Path)
            operation.add_argument("--smoke-image", required=True, type=Path)
    args = parser.parse_args()
    registry_path = Path(settings.MODEL_REGISTRY_PATH).resolve()
    if args.action in ("migrate", "downgrade-registry"):
        backup = args.backup.absolute()
        if (
            backup.parent != registry_path.parent
            or backup.resolve() != backup
            or backup == registry_path
        ):
            parser.error(
                "--backup must name a new file directly in the registry directory"
            )
    root = Path(settings.MODEL_ARTIFACT_ROOT).resolve()
    registry = RegistryV2(registry_path, repository_root=root)
    with SessionLocal() as db:
        if args.action == "pause":
            pause_admission(db, reason=args.reason_code)
        elif args.action == "resume":
            resume_admission(db, registry_path=registry_path, repository_root=root)
        elif args.action == "migrate":

            def validate(candidate):
                selected = PromotedModelSelection.from_candidate(
                    candidate, repository_root=root
                )
                return ModelPackageLoader(
                    package_manifest_path=selected.package_manifest_path,
                    feature_bank_dir=selected.feature_bank_dir,
                    device=settings.MODEL_DEVICE,
                    expected_manifest_sha256=selected.package_manifest_sha256,
                ).load()

            migrate_registry_v2(
                db,
                registry_path=registry_path,
                backup_path=args.backup,
                repository_root=root,
                actor=args.actor,
                package_validator=validate,
            )
            db.commit()
        elif args.action == "downgrade-registry":
            downgrade_registry_v1(
                db,
                registry_path=registry_path,
                backup_path=args.backup,
                actor=args.actor,
                reason=args.reason,
            )
            db.commit()
        elif args.action == "register":
            registry.register(
                db,
                ModelCandidateV2.model_validate_json(args.candidate_json.read_bytes()),
            )
            db.commit()
        else:
            arguments = {
                "environment": ModelStage(args.environment),
                "model_version": args.model_version,
                "actor": args.actor,
                "reason": args.reason,
            }
            if args.action == "remove":
                registry.remove(db, **arguments)
            elif args.action == "retire-rollback":
                registry.retire_rollback(db, **arguments)
            else:
                arguments["criteria"] = PromotionCriteria.model_validate_json(
                    args.criteria_json.read_bytes()
                )
                arguments["smoke_image"] = args.smoke_image.read_bytes()
                if args.action == "approve":
                    registry.approve(db, **arguments)
                else:
                    registry.set_default(
                        db, **arguments, rollback=args.action == "rollback"
                    )
            db.commit()


if __name__ == "__main__":
    main()
