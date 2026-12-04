# R2-02 prediction demo review

- Review ID — `VDDAI-REVIEW-2026-12-03-R2-02`
- Date — 2026-12-03, Asia/Tehran
- Task — [VDDAI R2-02, Implement upload, job status, results and history](https://app.notion.com/p/4250ab50ef6781779be6d261b0ec89bb)
- Worktree — `D:/Codes/visual-defect-ai-backend-r2-02`, branch `codex/r2-02-prediction-demo`
- Committed base, HEAD and merge base with `origin/master` — `96c75b6d4eade2f7c5e1ad5400d501c3408f3870`
- Subject — Ten unstaged tracked files and four untracked source or test files, all listed below. The index was empty. This audit report is separate from the implementation subject.

## Contract and acceptance criteria

- The Notion task requires an end-to-end upload, pending, failed and completed states, safe errors, the model identity, score, threshold and label, owner-only history, no unsupported explainability claims, and browser tests.
- The human approved Planner option A. It applies ADR 0017's no-default rule to both omitted and explicit admission selections while preserving operator bootstrap and verification. The plan calls for a one-at-a-time upload and job poll, a two-second interval with manual recovery after two minutes or a recoverable error, bounded owner-only history, session cleanup and late-response guards.
- The review used the approved Planner language, the standalone Coder handoff at `D:/VDDAI-local/r2-02-coder-1796304369/coder-handoff.md`, the [root instructions](../../AGENTS.md), [application instructions](../../app/AGENTS.md), [ADR 0017](../decisions/0017-bounded-multi-model-serving.md), the [workflow contract](../engineering/agent-workflow.md), and direct implementation, tests and public schemas.

## Verdict

`CHANGES REQUIRED`. One open correctness finding keeps this subject ineligible for QA under the repository workflow.

## Findings

### VDDAI-REV-001 — MEDIUM — A delayed history response can leave a finished prediction marked Processing

- Status — `OPEN`
- Location — [predictions.js](../../app/demo/assets/predictions.js#L181) lines 181–183 and [history response handling](../../app/demo/assets/predictions.js#L271) lines 271–274.
- Evidence — A Chromium probe used the real isolated R2-02 FastAPI and worker fixture. After the demo and worker reached `processing`, the probe clicked **Refresh history** and held the actual authenticated owner-only response containing `processing` for that prediction. The worker then completed the job. The detail panel rendered “Inspection completed.” before the probe released history. History rendered “Processing” for the same prediction and remained there after another 2.5 seconds. A second manual **Refresh history** showed “Completed.”
- Cause and impact — The terminal detail update skips history reconciliation whenever a history request exists. The request's identity guard establishes that the response belongs to the current history request, but that response can contain a snapshot older than the already displayed terminal detail. Terminal polling stops, so the two panels can continue conflicting until an unrelated reload or an explicit history refresh. This affects the status and history flows when reads overlap on a slow connection.
- Required action — Keep the selected history page and session guards intact while ensuring that an overlapping history response cannot leave a displayed row at an older status than the accepted terminal detail. Either reconcile that row against the fresher detail or arrange a bounded reconciliation for the page after the older request settles.
- Closure check — Add a Chromium regression that delays a real owner-only history response containing `processing`, lets the same job complete and render terminal details, then releases the response. Assert that the detail and visible history row converge without an additional user refresh. Verify that an in-flight change of page retains the requested page and that sign-out still discards outstanding responses.

## Acceptance-criteria coverage

| Criterion | Implementation and evidence | Assessment |
|---|---|---|
| Upload the selected registry version end to end | `predictions.js` sends `image` and the selected `model_version` in multipart. Chromium and the real worker fixture recorded the selected package after the default had changed. | Satisfied |
| Pending and terminal job states | The browser exercised queued, processing, failed, completed and needs-review detail. Detail polling uses one controller, two-second scheduling, a deadline and manual recovery. Chromium also reproduced the terminal/history mismatch. | Detail exercised. Cross-panel status remains open under `VDDAI-REV-001`. |
| Safe errors and fail-closed admission | Independent API tests confirmed the stable no-default 503, no queued row and storage cleanup for omitted, approved and unknown selectors. Chromium covered invalid and oversized uploads, stale selection recovery, rate feedback, ambiguous submission and safe failure copy. Registry tests covered first-default setup and validation before resume. | Satisfied |
| Model identity, score, threshold and label | Chromium compared all four fields with the persisted API detail after a default change. Rendering uses returned values and image-level wording. | Satisfied |
| Owner-only, bounded history and unchanged existing reads | The new server filter runs before sorting and paging. Scoped tests covered regular and administrator users, administrator default behavior, owner-only offsets and existing detail authorization. Chromium verified another owner's prediction was excluded. | Authorization and paging satisfied. Status integrity remains open under `VDDAI-REV-001`. |
| Browser regression, keyboard and narrow-screen flow, session isolation | Chromium passed the committed-scope runner from the working tree at 320 px. It exercised native keyboard traversal/submission, late detail response after sign-out and inactive-session cleanup. The scratch overlap probe established the missing timing case. | Existing browser coverage passes. Add the finding's case before re-review. |
| No unsupported explainability or scope expansion | The interface describes the recorded image-level result. Source inspection found no migration, dependency, worker, auth-policy, serving adapter, dataset, production artifact or deployment change. Existing worker resolution remains on the admitted package identity. | Satisfied |

## Checks run

- `git rev-parse HEAD refs/remotes/origin/master`, `git merge-base HEAD refs/remotes/origin/master`, `git status --porcelain=v1 --untracked-files=all`, `git diff --cached --exit-code`, and `git -c core.safecrlf=false diff --check` passed. Each of the 14 files matched the Coder manifest via `git hash-object -- <path>`. The full tracked delta and all four untracked files were inspected.
- `node --check app/demo/assets/demo.js`, `node --check app/demo/assets/predictions.js`, and `node --check app/tests/browser/test_prediction_demo.cjs` completed successfully.
- `D:/VDDAI-local/r2-02-coder-1796304369/python/python.exe -B scripts/validate_docs.py` passed before adding the report. Validation after the report write is recorded in the handoff result.
- `D:/VDDAI-local/r2-02-coder-1796304369/python/python.exe -m pytest -q --noconftest -p no:cacheprovider --basetemp <disposable-review-dir>/pytest app/tests/test_demo.py app/tests/test_prediction_api.py app/tests/test_prediction_demo_registry.py app/tests/test_registry_v2_migration.py` passed all 64 tests in 63.06 seconds using test mode and temporary SQLite. PyJWT reported 89 short-key warnings from the test configuration.
- `node app/tests/browser/test_prediction_demo.cjs` passed independently on Chromium 158.0.8127.89. Runtime used `NODE_PATH=D:/VDDAI-local/r2-01-coder/browser/node_modules`, the Coder's pinned Python, installed Chrome at `C:/Program Files (x86)/Google/Chrome/Application/chrome.exe`, and isolated temporary fixture data. The executable path was corrected after the initial launch attempt could not find Chrome.
- `node <disposable-review-dir>/history-overlap.cjs` reproduced `VDDAI-REV-001` on the same browser and real fixture, using the repository test with one timing probe inserted in an external scratch copy. The probe is retained at `%TEMP%/vddai-r202-review-probe-b4295872827f427fb14ef36eb92a70c0/history-overlap.cjs`.

## Checks not run by Reviewer

- The complete PostgreSQL-inclusive gate was run by the Coder. The provided `D:/VDDAI-local/r2-02-coder-1796304369/canonical.log` records 688 passing tests, exact dependency checks, docs validation, one Alembic head and changed-Python formatting. Independent review reran scoped tests and Chromium.
- Hosted CI, staging, cross-browser rendering, assistive-technology speech, and independent QA were outside this review. The evidence uses installed Chromium, loopback and synthetic fixture artifacts.

## Ordered remediation handoff

1. Obtain human selection and approval of `VDDAI-REV-001` for Coder remediation.
2. Address the overlapping reads in `app/demo/assets/predictions.js` and add the ordered browser assertions to `app/tests/browser/test_prediction_demo.cjs`. Preserve the current owner-only server query and page choice. Run the repository browser regression and applicable repository gate for the new subject.
3. Submit the exact new subject and verification for independent re-review of `VDDAI-REV-001`. QA entry requires an eligible current re-review verdict.

## Residual risks and assumptions

- Offset-based paging follows the existing newest-first API. Concurrent new submissions may change page contents. The reported finding concerns differing status values for the same visible prediction, including on the same page.
- The existing model selector can visually shorten long native options at 320 px. The details section exposes the full selected identifiers.
- Repository readme and production-readiness synchronization remains sequenced after an eligible review and QA result.
- Graphify was optional and unused. Review conclusions were verified against direct sources.

## Exact reviewed file blobs

```text
9ab2e438a5069d6f7555845314f3086e1f17aca2  app/api/routes/prediction.py
54f2ea34517e0c917d50a811d76a8c0197585af6  app/demo/assets/demo.css
b06a53c44c28692cf968da492038a232e15ede81  app/demo/assets/demo.js
e13d2fa34bf6ab8fc30f45fdc8ddfaf7ae0d4c8c  app/demo/assets/predictions.js
be10c7e45e92cde386e74efa097f52afa5cee349  app/demo/index.html
faa3ef2f5acae357b842cd40cf5248cab09a0abb  app/services/promoted_model_resolver.py
0380fdd7b0566d42006bd6bd4ee29aa074f7202f  app/services/registry_maintenance.py
fca05cf6f6f0b2cb317431d832f0fb3b0edf422c  app/services/registry_v2.py
9c4ae71ce284d7bf810f529a04a269192e982056  app/tests/browser/prediction_demo_fixture.py
627e26aaed43c718bdbea48063e36153d72dc4a7  app/tests/browser/test_prediction_demo.cjs
8a033634102739f5cd91223af8f58ebc99d86dbb  app/tests/test_demo.py
aa4e4cf79148344b99dfc63084ce971e8fc78302  app/tests/test_prediction_api.py
10de2682d21f4f9a8b2156949a790fa1629d4e34  app/tests/test_prediction_demo_registry.py
fe1067ffffc866c6c933cca187e67db2bd4663d1  app/tests/test_registry_v2_migration.py
```

## Process-learning evidence

- Observation — The browser regression held a job detail response across sign-out. An independent timing probe found an overlap between two valid same-session reads.
- Evidence — `VDDAI-REV-001`, `app/tests/browser/test_prediction_demo.cjs`, and the disposable `history-overlap.cjs` probe.
- Impact — Browser tests passed the normal happy path and cross-session stale-response case while a same-session consistency defect remained.
- Recurrence — first observed.
- Candidate improvement — For flows that render a shared state in multiple panels, consider one deterministic test in which a delayed read arrives after a newer state is rendered.
- Authority note — This evidence does not authorize any skill or workflow change.
