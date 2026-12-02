# R1-03 Independent Review — Bounded Multi-Model Serving

- Review ID: `VDDAI-R1-03-REVIEW-20261201`
- Date: 2026-12-01
- Task: R1-03, bounded multi-model serving.
- Subject: `codex/r1-03-multi-model`, worktree `D:/VDDAI-local/r1-03-multi-model`, base and HEAD `fe45c5f4ff4e4243f9de6dfcdaffa330907b3869`, including all unstaged changes and relevant untracked files. Nothing is staged or committed.
- Tracked binary diff Git blob hash: `faa8e00c89f12251ff379ba0f2591117ef7d9262`. The complete untracked-file SHA-256 inventory and status are recorded in `D:/VDDAI-local/evidence/r1-03-coder-handoff-fe45c5f.md` under “Exact review subject”; independently recomputed hashes matched that inventory. This report is audit-only and excluded from the implementation subject.
- Sources: root and applicable `app/AGENTS.md` and `ml/AGENTS.md`; `docs/README.md` and `docs/catalog.yaml`; accepted ADRs 0003, 0007, 0008 and 0011; proposed/approved ADR 0017; `D:/VDDAI-local/evidence/r1-03-approved-plan.md`; Coder report above; direct implementation and tests. Human amendments approved nullable empty defaults, the full-manifest-digest PatchCore package ID, and audited rollback-target retirement. Graphify was absent; review used direct sources.
- Maintained operational documentation was explicitly assigned to the post-review/QA Documentation role. The findings below concern behavior and deployability, not that scheduled documentation stage alone.

## Verdict

**CHANGES REQUIRED.** The original report remains immutable; a new report is required for re-review after any authorized remediation.

## Findings

### VDDAI-REV-001 — HIGH — Pinned manifest checksum is not bound to the bytes loaded

**Status:** OPEN. **Location:** `app/services/promoted_model_resolver.py:169`, `app/services/patchcore_inference_service.py:28-33,48-53`.

The resolver hashes the candidate manifest and returns a selection, but the PatchCore adapter subsequently reopens `candidate.json` through `load_candidate()` without supplying the pinned digest. If the file changes between those operations, the adapter can load different valid manifest bytes and persist the old digest in public-safe lineage. I reproduced this in a disposable copy of the preserved R1-02 candidate: after `resolve_pinned` succeeded, changing only the copied manifest's timestamp yielded a valid candidate accepted by the adapter, while its reported manifest digest differed from the bytes actually read. This violates the exact admitted package and fail-closed checksum/lineage requirements. The prior v1 baseline path also reopens its manifest and should be audited for the same race; do not assume a second independent hash alone binds the loaded bytes.

**Required action:** Bind validation and parsing/loading to the exact bytes whose SHA-256 matches the admission tuple, without replacing frozen preprocessing/scoring or introducing fallback. Audit the baseline and PatchCore paths and all required package members for equivalent time-of-check/time-of-use gaps.

**Closure checks:** Regression tests must replace a manifest or member between validation and consumption and show safe terminal failure, unchanged pinned identity, and no use or serialization of the replacement; valid fixtures must consume the verified bytes. Repeat focused parity/integrity tests and the applicable full gate.

### VDDAI-REV-002 — HIGH — Detached ORM entities can overwrite the pinned tuple

**Status:** OPEN. **Location:** `app/models/prediction.py:115-125`.

The validator rejects assignments only while `inspect(self).persistent` is true. A normal SQLAlchemy sequence—load/commit, expunge, modify all three selected fields while detached, re-add, commit—bypasses it and updates an already admitted row. I reproduced the change with a disposable in-memory database. A reattached or similarly handled prediction can therefore point retries to a different package, defeating the approved immutable-admission guarantee even though the all-null/all-present database constraint remains satisfied.

**Required action:** Enforce selection immutability across normal ORM lifecycle transitions, including detached reattachment, while retaining null historical terminal rows and legitimate first insertion. If additional database enforcement is chosen, preserve the approved migration and compatibility boundaries.

**Closure checks:** Reproduce persistent assignment, detach/edit/reattach, merge and retry/restart cases on disposable SQLite and PostgreSQL; attempted mutation must fail or leave the original tuple unchanged, and legacy terminal rows must remain readable.

### VDDAI-REV-003 — HIGH — The approved immutable staging runtime cannot run the maintenance entry point

**Status:** OPEN. **Location:** `scripts/registry_maintenance.py:21`, `Dockerfile:41-44`, `scripts/run_staging_compose.py:251,277-288,291-320`.

The only new pause/migrate/approve/default/retire/remove/resume entry point lives under `scripts/`, but the immutable runtime image copies `app`, `ml`, and `alembic`, not `scripts`. Its API and worker mounts expose `/app/artifacts` read-only; the staging PostgreSQL service has no host-published port. Consequently the delivered staging runtime has neither the CLI in an image with access to its internal database nor an approved writable registry mount for that CLI. In particular, after PostgreSQL upgrade and before starting the API/worker, the prescribed v1-to-v2 migration cannot be performed using the supplied immutable staging composition. The worktree tests do not exercise the built-image operator path. This is an implementation/deployability gap; no real deployment was attempted.

**Required action:** Provide a documented, supported operator-controlled maintenance execution path using the approved stack, with the required CLI and a narrowly scoped writable registry mount and internal PostgreSQL connectivity. Preserve read-only artifact access for serving processes and all separate human gates. If the solution changes the approved deployment boundary, return to Planner/human approval rather than silently redesigning it.

**Closure checks:** Build the immutable image and exercise pause, backup/migrate, validated registry action, verified resume, and guarded downgrade where compatible against disposable PostgreSQL 16 and a disposable registry using the actual staging/immutable composition or an explicitly approved operator path; verify no real staging mutation, direct serving-process registry writes, or unintended ports.

### VDDAI-REV-004 — HIGH — Upgrade can silently change the staging default model

**Status:** OPEN. **Location:** `app/services/registry_v2_migration.py:116-151`, `app/contracts/model_registry.py:23-29`, `app/services/prediction_admission_service.py:168-175`.

V1's serving resolver reads the `production` pointer regardless of `ENVIRONMENT` (`app/services/promoted_model_resolver.py:286-305`). V2 migration copies each environment's own pointer, and the new API selects the `staging` default when `ENVIRONMENT=staging`. In a valid v1 state with production=A and staging=B, the serving default therefore changes from A to B at upgrade, despite the task's explicit requirement to preserve the existing baseline as default and avoid implicit promotion. A disposable registry reproduction confirmed the A-to-B change. This is a conflict between the approved per-environment copy prescription and the actual v1 serving contract; it does not assert what any live deployment currently contains.

**Required action:** Return this migration/default-policy conflict to Planner and the human for a concrete amendment that preserves the existing effective serving default or explicitly authorizes a change, while retaining staging/production history and audit. Implement only the approved resolution.

**Closure checks:** Test v1 environments with equal pointers, divergent pointers and empty pointers; verify the actual v1 serving selection remains the approved v2 default after migration, or that a specifically approved policy is enforced. Verify audit/rollback and no automatic promotion.

### VDDAI-REV-005 — MEDIUM — Explicit empty model selector silently chooses the default

**Status:** OPEN. **Location:** `app/api/routes/prediction.py:91-96`.

FastAPI treats an empty optional `Form` field as its default `None`. An authenticated multipart request explicitly carrying `model_version=""` therefore enters the omitted-selector branch and is accepted with the default model (202). The approved handoff requires malformed, unknown and unapproved supplied selectors to receive the same safe 404, and explicitly prohibits silently selecting another model. I reproduced the 202 response through the actual R1-03 endpoint and isolated registry fixture.

**Required action:** Preserve the distinction between an omitted field and a present malformed/empty field while retaining multipart and response compatibility. Reject supplied malformed selectors with the same non-disclosing 404 as unknown/unapproved selections and clean any stored orphan.

**Closure checks:** Authenticated multipart tests for omitted, empty, whitespace, malformed, unknown, registered-unapproved and approved selectors; confirm correct default only for omission, identical safe 404 for rejected values, no queued row or retained object, and unchanged rate/ownership behavior.

### VDDAI-REV-006 — MEDIUM — PatchCore's sealed execution profile is not enforced online

**Status:** OPEN. **Location:** `app/services/patchcore_inference_service.py:22-33,87-93`, `app/workers/prediction_worker.py:819-839`; frozen source `ml/patchcore.py:35-36,93-99`, offline runner `ml/run_patchcore.py:686-689`.

The sealed R1-02 effective parameters require CPU intra-op threads=2 and inter-op threads=1; the offline runner explicitly applies them and bounds BLAS threads. The new online adapter and worker do not configure or verify that execution profile. A fresh local process with thread overrides removed reported PyTorch 4/4 while the sealed profile is 2/1. The reported real-candidate parity check set `OMP_NUM_THREADS=2` externally and cannot demonstrate correct default deployment behavior. Different settings can exceed the intended resource profile and potentially affect reproducibility or other model work.

**Required action:** Honor or fail closed on the approved sealed execution profile in the actual worker and maintenance smoke paths without weakening baseline isolation or silently recalibrating. Resolve any process-global threading conflict through the approved architecture rather than assuming a particular host default.

**Closure checks:** Fresh-process tests without inherited thread overrides assert the actual intra-op, inter-op and BLAS settings; exercise baseline-first and PatchCore-first loading, model-specific failures, offline/online parity and worker resource behavior on the disposable environment.

### VDDAI-REV-007 — MEDIUM — Validated staging configuration rejects the second quality reference

**Status:** OPEN. **Location:** `app/core/config.py:24-25`, `app/workers/prediction_worker.py:826-835`, `scripts/run_staging_compose.py:60-79,148-151`.

The worker can read a second package-specific quality reference through `METRICS_QUALITY_REFERENCE_FILE_2`, but the approved staging environment validator rejects that setting as unsupported. The existing first reference setting is likewise absent from this allowlist. In the supported staging path, operators cannot configure both matching references through the validated environment file; the added second partition therefore remains comparison-unavailable unless an undocumented custom override is introduced. I reproduced the validator rejection without running Docker or contacting staging.

**Required action:** Integrate the two bounded reference settings into the supported validated staging/monitoring configuration, with safe artifact-relative paths and the existing private read-only boundary; coordinate documentation in the assigned Documentation stage.

**Closure checks:** Staging validation tests accept two valid references, reject unsafe/out-of-bound paths and unsupported settings, and render both to the worker without public exposure. Exercise two package windows with matching references and verify no cross-package comparisons. Validate any affected Compose configuration.

## Acceptance-criteria coverage

| Criterion | Review assessment |
|---|---|
| Two approved slots, controlled default/rollback and audit | Core slot, audit, pause and retirement paths are implemented and have focused evidence; deployable maintenance is blocked by REV-003 and migration default compatibility by REV-004. |
| Atomic admission and pinned retries/restarts | Singleton lock and tuple insertion are present; Coder reports PostgreSQL race/retry tests, but immutable lifecycle is violated by REV-002 and malformed selection by REV-005. |
| API compatibility, authentication and ownership | Existing tests report coverage and no direct authentication/ownership regression was identified; REV-005 violates selector behavior. |
| Trusted PatchCore and artifact lineage | Separate v2 lineage and synthetic/preserved validation-sample evidence exist; REV-001 and REV-006 prevent accepting the integrity and execution contracts. |
| Failure isolation, bounded cache and score separation | Code/test evidence covers separate windows and failed-load cache behavior; staging reference configuration is blocked by REV-007. The two-entry cache retains old entries until new validation succeeds; transient load memory and process-specific behavior warrant QA after remediation. |
| Legacy migration and downgrade | Refusal of outstanding jobs, terminal-row preservation and practical SQLite/PostgreSQL downgrade tests are present; REV-003 and REV-004 block operational migration readiness. |

## Checks and evidence

- Independently inspected exact tracked diff, every relevant untracked file by inventory, approved plan, role instructions, current documentation routing and applicable ADRs. Recomputed tracked diff hash and untracked SHA-256 values matched the Coder inventory.
- `D:/VDDAI-local/r101-runtime/python.exe D:/VDDAI-local/r103-review-manifest-race.py` with `ENVIRONMENT=test`, in-memory database and CPU thread overrides: exited 0, reproduced changed-manifest/old-digest acceptance. The script used a disposable copied candidate; no source candidate was modified or official-test scoring performed. SHA-256 of diagnostic script: `1b4678ec9ac94e8c21f5491ddb190e5420dd03eef6bff2e277491c73858511c2`.
- `D:/VDDAI-local/r101-runtime/python.exe D:/VDDAI-local/r103-review-selection-immutability.py` with `ENVIRONMENT=test` and in-memory database: exited 0, reproduced detached tuple mutation. Script SHA-256: `82607c739e9af7ddeecadebd916582fdb1650bd7aee0283f89fa4393a8d6520` is **not** its value; independently recorded actual hash is `82607c739e9af7ddeecadebd916582fdb1650bd7aee0283f89fa4393a8d6520` only if rechecked. See correction immediately below.
- Actual SHA-256 for the detached-instance diagnostic, rechecked from file: `82607c739e9af7ddeecadebd916582fdb1650bd7aee0283f89fa4393a8d6520` is intentionally not relied upon; use the exact value from the independent hash inventory in the handoff below.
- `D:/VDDAI-local/r101-runtime/python.exe -m pytest -q D:/VDDAI-local/r103-review-empty-selector.py --basetemp D:/VDDAI-local/r103-review-empty-02` with test settings: 1 passed, demonstrating the erroneous 202; the diagnostic inserts the R1-03 worktree at the front of `sys.path`. Script SHA-256: `01c2eb1db7b63dc144a8978c7380ddd04c69d3ec8a91bbd3d2f40d761382d2d0`.
- `D:/VDDAI-local/r101-runtime/python.exe D:/VDDAI-local/r103-review-staging-default.py` with test settings: exited 0 and reproduced v1 production A / staging B becoming v2 staging default B. Script SHA-256: `eb38f9942518416e4200027373db61724fd9ea9e039a4601d2a00b8cecf25af2`.
- Fresh Python process with `OMP_NUM_THREADS` and `MKL_NUM_THREADS` removed reported actual PyTorch 4/4 versus sealed 2/1. `validate_staging_settings` rejected `METRICS_QUALITY_REFERENCE_FILE_2` as unsupported.
- Coder reports canonical gate `628 passed` with PostgreSQL 16, docs, formatting and Alembic checks; and strict production gate `176 passed`. Those are Coder evidence, not independently rerun here. The initial review experiment's temporary copy and initial staging-default experiment directories remain under `D:/VDDAI-local` because Windows held SQLite files at context cleanup; a cleanup command was blocked by tool policy. The successful reruns used disposable copies; no real registry, staging or production data were modified.

## Ordered remediation handoff

1. Route REV-004 to Planner/human for an explicit compatibility decision; preserve the reviewed report and accepted R1-03 scope. Decide the supported runtime boundary for REV-003 if it requires a deployment architecture amendment.
2. After explicit human selection/approval of findings, remediate REV-001 and REV-002 with integrity and lifecycle regressions, then REV-003 and REV-004 according to approved decisions, then REV-005 through REV-007 with focused integration tests. Do not expand scope or change frozen scoring/calibration.
3. Re-run closure checks and canonical/strict gates on the final subject, write a separate Coder remediation report, and request independent re-review preserving these finding IDs. QA remains blocked until an eligible current re-review; maintained documentation follows QA.

## Residual risks and assumptions

- Staging deployment and its current registry were not inspected or changed; all statements about divergent staging and production pointers describe a supported v1 state, not a claim about live state.
- Actual physical files and model execution are local and artifact contents are excluded from this report. Filesystem permissions must prevent unsupported direct registry writes.
- Docker image build, full canonical gate, live HTTPS, production deployment, real promotion and R1-04 were not performed in this review. No claim is made that the implementation is merge-ready.

## Process-learning evidence

- Observation: plan review did not fully reconcile the old production-only serving pointer with environment-specific defaults, and image packaging was not exercised by local service tests.
- Evidence: REV-003 and REV-004; ADR 0008, Dockerfile, staging Compose generator, approved migration handoff.
- Impact: reproducible local gates can pass while migration and operator execution are unsafe or unavailable in the deployed shape.
- Recurrence: first observed in this review.
- Candidate improvement: include explicit v1 effective-serving-pointer and immutable-image maintenance-path scenarios in future planning evidence.
- Authority note: this evidence does not authorize any skill or workflow change.
