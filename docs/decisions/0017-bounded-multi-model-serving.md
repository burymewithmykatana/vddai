# ADR 0017 — Bounded Multi-Model Serving

- Status: Accepted
- Date: 2026-12-01
- Amends: [ADR 0003](0003-production-inference-contract.md), [ADR 0007](0007-controlled-model-registry.md), [ADR 0008](0008-registry-selected-production-package.md), and [ADR 0011](0011-database-backed-prediction-admission.md)

## Context

The v1 registry selects one production package at worker execution time. A
queued job therefore cannot retain its original selection across a promotion.
PatchCore also has a different sealed candidate and lineage from the v1
ResNet-18 KNN package.

## Decision

Keep FastAPI, the PostgreSQL queue, SQLite registry, and polling workers. Each
environment has at most two approved versions and one explicitly selected
default. A new environment may have no default; admission fails closed until
one is selected. Production approval requires prior staging approval.

An authenticated request may select an approved registry version. Admission
holds the PostgreSQL singleton lock while it resolves the version and commits
the version, package ID, and manifest SHA-256 with the queued row. Every worker
attempt resolves that exact tuple, including after a retry, restart, promotion,
or rollback. It never substitutes a different package. Existing terminal rows
and v1 lineage are preserved. The public result `model_version` continues to
mean package ID. PatchCore lineage uses the separate
`vddai.inference_package.patchcore.v2` contract; its package ID is `patchcore-`
followed by the full lowercase SHA-256 hex digest of `candidate.json`.

Registry changes require a committed PostgreSQL admission pause. The operator
performs the SQLite transaction while holding the pause row, validates the
result and required artifacts, then explicitly resumes admission. A crash or
ambiguous outcome leaves admission paused for inspection. Direct SQLite
writes must be prevented by filesystem and deployment controls. This is not a
distributed transaction. Audit records remain append-only evidence.

Neither the default nor rollback target may be removed from the approved set.
An operator may explicitly retire the expected rollback target while paused
only after outstanding jobs referencing it have settled. The action records
the actor, reason, environment, target, active default and time. Removing the
slot is a separate audited action. Production changes remain subject to their
own human approval. Artifacts referenced by outstanding jobs must be retained.

Trusted code-owned adapters serve the baseline and frozen PatchCore candidate;
arbitrary uploaded model code is not accepted. The worker cache retains at
most two validated adapter/package pairs. Monitoring keeps separate bounded
windows and matching references per package; raw scores are never pooled.

## Migration and consequences

Stop the v1 API to stop new admission while v1 workers drain legacy queued and
processing jobs, including retry-waiting jobs; the v1 admission row has no
pause field. Stop workers after the drain. PostgreSQL upgrade locks predictions and refuses outstanding
rows; it preserves terminal records and starts admission paused. Registry v1
upgrade takes and verifies a backup, validates candidates, preserves v1 JSON
and audit history, and retains the effective v1 production default in both
environments. An empty production pointer leaves both defaults empty. Staging
keeps its previous active and rollback versions as approved alongside the
effective default. Each distinct version requires existing staging approval.
Migration aborts if the set exceeds two versions or lacks approval evidence.
The migration records the original pointers, new default, ordered approved
versions, actor and timestamp in the maintenance history. Downgrade requires
settled jobs, an empty second slot, compatible candidates and history, and a
state representable in v1. Divergent staging and production selections that
occupy both slots therefore block downgrade. An empty effective default with
one preserved historical staging selection can round-trip.
Backups and any actual downgrade require the applicable operator and human
gates. These constraints trade operational coordination for reproducible
admission-time model selection without introducing infrastructure.

## Immutable staging maintenance

Run schema and registry maintenance through the operator-invoked Compose
maintenance profile using the same application image digest as the API and
worker. It uses internal PostgreSQL, publishes no port, and mounts only the
registry directory writable within the artifact tree. The serving containers
retain read-only artifact access. Take and verify backups before upgrading.
After draining and stopping the old workers, run the PostgreSQL upgrade, then
the registry migration. Start matching serving containers, validate the
deployment, and explicitly resume admission.
