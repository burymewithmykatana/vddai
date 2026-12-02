# R1-03 independent re-review R2

Review ID VDDAI-R1-03-20261202-R2, 2026-12-02. Working branch codex/r1-03-multi-model at fe45c5f4ff4e4243f9de6dfcdaffa330907b3869. The reviewed subject includes the complete unstaged tracked diff blob e2b5530992f44c70c3423a90e0a3f9dfe9353f72 and 14 untracked implementation files identified by SHA-256 in D:/VDDAI-local/evidence/r103-dec02-subject.md. Two pre-existing untracked review reports are audit only. This report is also excluded.

Contract sources include the root, app and ml instructions, accepted ADRs 0003, 0007, 0008, 0011, 0012, 0014 and 0017, the approved R1-03 plan and remediation handoff, current monitoring runbook, and the original Coder handoff and remediation supplement in D:/VDDAI-local/evidence. The [original review](2026-12-01-r1-03-multi-model-serving.md) and [diagnostic checksum correction](2026-12-01-r1-03-multi-model-serving-correction.md) remain immutable.

## Verdict

**CHANGES REQUIRED.** All seven original findings are verified resolved. One new regression affects operator quality reporting.

## Actionable finding

### VDDAI-REV-008 — MEDIUM — A healthy idle worker produces an unreadable quality report

**OPEN.** In app/services/quality_monitor.py lines 364–369, the partitioned collector emits no quality series when there are no active windows. This occurs immediately on worker startup and again when all observations expire. In scripts/report_quality_shift.py lines 58–76, the parser takes the legacy metrics branch and raises ValueError because comparison_ready and window_count are absent. The private worker scrape succeeds. The operator report then fails for a normal zero-traffic state. The existing runbook specifies an unavailable comparison with null warnings for insufficient observations.

Independently reproduced from the task worktree using the pinned Python runtime with the worktree first on sys.path. The legacy QualityWindow(None) in a CollectorRegistry generated a report with observations 0, comparison unavailable and warnings null. A fresh WorkerMetrics().registry passed through generate_latest and report_from_scrape raised ValueError: Required quality metric is unavailable. The startup reproduction uses no DB, fixture content or network. Expiry follows from the shared _expire call during collect.

**Required remediation and closure.** Preserve a valid zero-observation report on startup and after the last package window expires. Continue to reject a malformed or incomplete scrape and isolate populated package windows. Exercise the actual WorkerMetrics exporter and report parser together on startup, after expiry, with two live identities and with malformed input. Verify the accepted empty-report contract without inventing a package identity, treating arbitrary input as a healthy idle scrape, or aggregating different model scores. Run the focused monitor and report tests and applicable final gates.

## Prior findings and acceptance evidence

| ID | Status | Implementation and closure evidence |
|---|---|---|
| VDDAI-REV-001 | VERIFIED RESOLVED | The baseline promoted loader consumes checked manifest, threshold, feature-bank and checkpoint snapshots. The online PatchCore loader compares the pinned manifest digest, reads verified members and retains checkpoint bytes for the extractor. Substitution and terminal-failure regressions plus real sealed normal-validation parity cover the original defect. |
| VDDAI-REV-002 | VERIFIED RESOLVED | Version-specific DB triggers in SQLite and PostgreSQL reject pin updates, including direct SQL. ORM and migration coverage includes detached/merged instances, retries and legacy null data. |
| VDDAI-REV-003 | VERIFIED RESOLVED | Docker build includes the narrowly allowed maintenance module. The generated profile uses the same image, internal DB and constrained writable registry mount. Coder exercised pause, upgrade, backup verification, resume, both downgrades and terminal-data preservation on the disposable Compose project. |
| VDDAI-REV-004 | VERIFIED RESOLVED | Migration preserves effective v1 production selection for staging, retains approved historical versions and records original pointers. Missing approval or a third required version aborts. Registry and migration tests cover divergent, equal and empty states. |
| VDDAI-REV-005 | VERIFIED RESOLVED | The multipart route examines original form values and keeps a schema declaration. Tests distinguish omission, an approved selection and malformed, repeated, file-valued or unapproved selectors. They verify the safe response, cleanup, pin and rate behavior. |
| VDDAI-REV-006 | VERIFIED RESOLVED | Worker and operator entry points establish Torch and BLAS settings before inference, and PatchCore checks them at use. Fresh-process tests cover both model orders without inherited overrides, profile drift and baseline isolation. |
| VDDAI-REV-007 | VERIFIED RESOLVED | Staging accepts both bounded reference settings under the read-only monitoring root. Focused tests exercise safe paths, private metrics and per-package observations. The new idle-report defect is distinct from staging path validation. |

Other reviewed boundaries include the admission lock and pause, per-job retry identity, bounded cache, separate model lineage and human-controlled transitions. The real parity evidence used a preserved normal-validation sample. No training, official-test retuning or live promotion was required.

## Verification

- Independently recomputed git hash-object for the output bytes of git diff --binary HEAD, compared git ls-files --others --exclude-standard against the inventory, and verified all 16 untracked SHA-256 values before writing this report. All matched.
- Independently exercised the real scrape-to-report path. With the repository root at sys.path[0], report_from_scrape(generate_latest(WorkerMetrics().registry).decode()) failed on idle. The same operation with a legacy QualityWindow(None) collector returned the documented unavailable report. An initial invocation without the explicit worktree import path loaded the other checkout and was discarded.
- Inspected the Coder gate logs. The final verify.ps1 -IncludeFormatting -IncludeDockerConfig gate passed 666 tests, and python -m scripts.run_production_gate passed 183 tests with 483 deselected. The disposable maintenance exercise used local image ID sha256:f97eb069ddc7165a9bc6fac5c367570354d857be4ae8566b76e0f42091326585. These are Coder results for the verified subject. The reviewer reused them and did not rerun the complete suites or rebuild the image.
- No live deployment, registry action, production data access or promotion was performed. The bounded rehearsal establishes local operability. Actual deployment identity and human promotion gates remain separate.

## Ordered handoff and remaining risk

Return VDDAI-REV-008 to the bounded Coder remediation flow. Preserve this and both prior reports. Obtain a fresh independent re-review on the changed subject before QA and maintained documentation. This report authorizes no implementation, deployment, or merge. Until remediation the report command can misrepresent ordinary inactivity as an operational error.

## Process-learning evidence

- Observation: per-package monitoring tests can pass even when expiry removes every series required by the report reader.
- Evidence: VDDAI-REV-008 and the fresh WorkerMetrics scrape reproduction.
- Impact: idle workers lose their normal operator report.
- Recurrence: first observed in this review.
- Candidate improvement: exercise empty and expired snapshots at the exporter-to-reader boundary.
- Authority note: this evidence does not authorize skill or workflow changes.