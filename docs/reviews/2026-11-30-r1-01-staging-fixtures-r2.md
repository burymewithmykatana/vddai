# R1-01 staging fixture re-review

- Review ID `R1-01-REV-2026-11-30-002`
- Date 2026-11-30
- Task [R1-01 — Verify existing ResNet-18 KNN serving](https://app.notion.com/p/4250ab50ef678188b9afd1e89c0b1141)
- Scope Independent re-review of the local staging runner and tests, before staging use.
- Prior evidence [Original immutable review](2026-11-30-r1-01-staging-fixtures.md)
- Subject Branch `codex/r1-01-verify-resnet-serving` in `D:/VDDAI-local/r1-01-verify-resnet-serving`. Base, HEAD, local `master`, and merge base resolve to `0b88ed7b24c43850cfafb48a90094886e68b21ab`. The committed range and index are empty. The two files below are unstaged and comprise the full implementation subject. The original report and this new report are untracked audit evidence. The original report still has SHA-256 `39C8F2A5593EC302874EBCF4D188EB6178350F7C577EE2A8E6EF3B51C936815D`.

| Reviewed file | SHA-256 |
| --- | --- |
| [Staging smoke runner](../../scripts/smoke_staging.py) | `798BE0CCF16D422F8EEF81B54A8687E34AB3D31D9549C7C49B5B53E83AADF093` |
| [Staging smoke tests](../../app/tests/test_smoke_staging.py) | `1157DDC7CB3EBB39398AC599E4DC0DCBC2DC9ED27EBE7A6125A09C1160249CE6` |

## Contract sources

The approved Planner handoff requires paired optional arguments for a bounded, digest-matched external PNG, preflight before networking, upload of the exact verified bytes, and compatibility with the generated probe and existing receipt and recovery paths. The human approved remediation of `VDDAI-REV-001` only. This pass uses the original review to identify the finding and the current repository sources to establish behavior. The approved handoff and approval are recorded in Codex chat `01a22354-c7c1-70a2-9f7b-a827a653ecd1`. [Repository instructions](../../AGENTS.md), [application instructions](../../app/AGENTS.md), [workflow](../engineering/agent-workflow.md), [staging runbook](../engineering/production-readiness.md), [staging ADR](../decisions/0014-single-host-staging-environment.md), [prediction schema](../../app/schemas/prediction.py), [shared image preprocessing](../../app/services/image_preprocessing_service.py).

## Verdict

**PASS** for the two-file local runner subject. Independent local QA is eligible against the recorded hashes. Live staging evidence remains pending under the separate operator approval gate.

## Findings

### VDDAI-REV-001 · MEDIUM · Preflight accepts a PNG whose pixels cannot be decoded

- **Status** VERIFIED RESOLVED
- **Location** `scripts/smoke_staging.py` lines 200–215 and `app/tests/test_smoke_staging.py` lines 338–356. [Runner](../../scripts/smoke_staging.py), [regression](../../app/tests/test_smoke_staging.py).
- **Required action and verified result** The loader applies the existing encoded-size, SHA-256, format, pixel-limit, and structural checks. It opens a fresh stream over the same in-memory PNG inside the existing supervised child and calls `load()`. A decode error reaches the existing `invalid_fixture_png` handler while the receipt is at `preflight`. The loader still returns the original bytes. No request or pending reservation occurs before successful fixture validation.
- **Closure evidence** The regression checks that the corrupted but correctly hashed PNG passes Pillow's structural check and raises during pixel decode. It then checks the receipt stage and error, zero requests, and absence of a pending reservation. The independent focused selection passed that regression, the original-byte multipart and generated-probe cases, and the adjacent deadline and recovery checks. Both approved fixtures passed the final loader with their declared digests.

There are no new actionable findings.

## Acceptance criteria and evidence

| Local criterion | Verified evidence |
| --- | --- |
| Reject invalid fixtures before side effects | The focused tests cover paired options, checksum and path errors, byte and pixel limits, and a structurally valid PNG with a broken compressed pixel stream. Failure retains `preflight`, `invalid_fixture_png`, and `not_required` cleanup status in the regression. |
| Keep pixel decode within the supervisor deadline | The CLI passes the fixture options to the bounded subprocess. The loader runs ahead of accounts, HTTPS, and the reservation in that child. Existing timeout and pending-state recovery cases passed in the focused selection. |
| Upload precisely the verified bytes and check dimensions | The multipart assertion passed after replacing the fixture file following preflight. The positive fixture case binds its declared checksum to the pending record and checks non-square dimensions throughout readback. Both approved dataset fixtures passed SHA-256, structural and pixel checks, and original-byte comparison offline. |
| Preserve generated probe, v2 receipt, and reconciliation | The generated flow passed with no added fixture field. The fixture-mode hash remains confined to the protected pending record and joins to the v2 receipt by run ID. Competing-reservation and new-process recovery checks passed. |
| Preserve serving and data contracts | The exact reviewed delta affects the smoke client and tests only. The API, worker, database, model, preprocessing, artifact selection, authorization, and score rule keep their existing contracts. |

## Checks run

- Independently inspected `git diff -- scripts/smoke_staging.py app/tests/test_smoke_staging.py`. Ran `git status --porcelain=v1 --untracked-files=all`, `git rev-parse HEAD master`, `git merge-base HEAD master`, `git log --oneline master..HEAD`, `git diff --cached --quiet`, `git diff --check`, and `Get-FileHash -Algorithm SHA256` on the two implementation files and original report. No staged or committed change. Reversing only the three loader lines, two imports, and regression test in memory reproduced both SHA-256 values in the prior review.
- With pinned runtime `D:/VDDAI-local/r101-runtime/python.exe`, ran `python -m pytest -q -p no:cacheprovider --basetemp <disposable-external-dir> app/tests/test_smoke_staging.py -k 'fixture or complete_flow_checks_ownership or supervisor_bounds_blocked_resolver or new_process_recovers_pending or competing_reservation_between'`. Result **19 passed, 80 deselected**. Used test environment, an in-memory SQLite URL, and no configured PostgreSQL test URL.
- Used the same runtime to pass disposable copies of the two approved MVTec AD tile fixtures through the final fixture loader. Both matched the approved SHA-256, decoded successfully at 840 × 840, and returned the original bytes. Temporary directories from these independent checks were cleaned up.
- Reused the Coder's canonical gate result for this exact executable subject. `.\scripts\verify.ps1 -PythonCommand 'D:/VDDAI-local/r101-runtime/python.exe' -IncludeFormatting` passed exact dependency checks, documentation validation, the single Alembic head `20260821_04`, changed-file Black, and pytest with **576 passed and 7 skipped**. The Coder's separate smoke run passed **99 tests**.

## Checks not run

- The canonical gate ran once on the final executable change. This review used independent targeted checks and the recorded canonical result.
- Deployment, SSH, live HTTPS, staging database or storage inspection, and remote mutation were outside this re-review. The last authenticated deployment observation from November 28 is historical. The live gate still requires exact deployment, artifact checksums, worker readiness, and two reconciled observations of the intended staging candidate.

## Handoff

1. Run independent local QA against the exact file hashes above. There are no open findings in the re-review.
2. Present the live staging approval request. Confirm the expected running image `ghcr.io/burymewithmykatana/vddai@sha256:5156998477ddc798e4bcea8ebb33329ab10d03ec71321eb185b9d3611da64470` and the selected package before any submission. Keep the two authorized runs and their persisted evidence tied to the observed deployment.
3. Reconcile the first run before the second. If an upload outcome is ambiguous, require operator reconciliation of the exact prediction and stored image. Keep deletion subject to explicit authorization.

## Residual risks and assumptions

Local test transport proves client behavior. Deployment identity, the running worker, deployed package checksums, and persisted lineage still require separately authorized live evidence. The operator must keep local account configuration, fixture files, and pending state protected.

## Process-learning evidence

- **Observation** Removing the remediation in memory reproduced both prior reviewed file hashes.
- **Evidence** Original review `R1-01-REV-2026-11-30-001`, finding `VDDAI-REV-001`, and byte-level comparison of the two files.
- **Impact** Confirmed that all implementation changes since the previous review were the approved decode and regression.
- **Recurrence** unknown.
- **Candidate improvement** None.
- **Authority note** This evidence does not authorize a skill or workflow change.
