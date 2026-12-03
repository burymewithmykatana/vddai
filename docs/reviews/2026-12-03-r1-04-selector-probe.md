# R1-04 authenticated model-selector probe review

Review ID VDDAI-R104-2026-12-03. Base and HEAD 39aa07799395ddb3bc07866782b73a66b66f333d on codex/r1-04-verify-dual-model. The unstaged binary diff blob is bccb9d9f1d72a0cc89057aa1b9ff411cd15c002a. No staged delta or untracked implementation files. This report is audit evidence outside the reviewed change.

**Verdict PASS for the probe change.** The exact published-image disposable rehearsal and independent release QA remain open.

The authenticated staging probe preserves omitted selection, health checks, bounded supervisor, protected account inputs, and pending-run records. Explicit mode requires default-health identities and an expected manifest digest before network activity. The multipart builder appends the validated ASCII-safe registry version and reuses the original image bytes. Completion checks the result package and returned PatchCore registry identity and manifest digest. A mismatch retains the pending state and fails the probe. Existing owner readback and non-owner denial checks still run after successful inference. The helper remains compatible with callers using only image bytes.

Regression coverage in app/tests/test_smoke_staging.py exercises omission, selected upload and independent default health, preflight failure with no requests or reservation, and mismatched digest. app/tests/test_inference_contract.py supplies a valid PatchCore lineage fixture. The API and database contracts are outside this probe delta.

Observed final Coder logs record the pinned canonical gate with 670 passed and the strict production gate with 183 passed and 487 deselected. Independent review used the complete Git diff, exact subject inventory, approved plan, accepted ADR 0017, and final gate logs. No live request was part of the review. Require exact-image evidence for both model families, ownership, retry across restart, package failure isolation, and resource measurements before closing R1-04. Release publication requires human approval.

## Process-learning evidence

- Observation: default health and selected prediction identity represent independent contracts.
- Evidence: explicit selection smoke regression.
- Impact: the probe verifies a selected model against its own persisted lineage.
- Recurrence: first observed in this review.
- Candidate improvement: none.
- Authority note: this evidence does not authorize skill or workflow changes.
