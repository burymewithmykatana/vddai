# R2-02 prediction demo re-review

- Re-review ID — `VDDAI-REVIEW-2026-12-03-R2-02-R2`
- Date — 2026-12-03, Asia/Tehran
- Task — [VDDAI R2-02, Implement upload, job status, results and history](https://app.notion.com/p/4250ab50ef6781779be6d261b0ec89bb)
- Prior review — [VDDAI-REVIEW-2026-12-03-R2-02](2026-12-03-r2-02-prediction-demo.md), Git blob `6b42f39756855b4fe6a0652184b9d053d462bb5f`
- Subject — `D:/Codes/visual-defect-ai-backend-r2-02` on `codex/r2-02-prediction-demo` with committed base, HEAD and `origin/master` merge base `96c75b6d4eade2f7c5e1ad5400d501c3408f3870`. The index was empty. The exact ten modified tracked files and four untracked implementation and test files are identified below.
- Scope — The human approved remediation of `VDDAI-REV-001`. The Coder handoff and complete subject manifest are under `D:/VDDAI-local/r2-02-history-remediation-1796305938/`. Three blobs changed since the prior review. The other eleven implementation and test blobs, and the prior audit report, matched their recorded identities.

## Contract and acceptance criteria

The [original review](2026-12-03-r2-02-prediction-demo.md) records the task, approved option A and full acceptance matrix. The re-review applied the original closure checks, the [root instructions](../../AGENTS.md), [application instructions](../../app/AGENTS.md), [ADR 0017](../decisions/0017-bounded-multi-model-serving.md), and the [workflow contract](../engineering/agent-workflow.md).

## Verdict

`PASS`. This exact subject is eligible for independent QA.

## Findings

### VDDAI-REV-001 — MEDIUM — A delayed history response can leave a finished prediction marked Processing

- Status — `VERIFIED RESOLVED`.
- Implementation — [Terminal detail handling](../../app/demo/assets/predictions.js#L182) marks the active history read invalid when a newer terminal status arrives. [History response handling](../../app/demo/assets/predictions.js#L259) skips invalidated payloads and re-reads the requested offset after the matching request settles. A replacement request clears the old invalidation at start. [Session cleanup](../../app/demo/assets/predictions.js#L303) clears the request and invalidation before a later session can render its own history.
- Fresh closure evidence — On Chromium 158.0.8127.89, the [regression](../../app/tests/browser/test_prediction_demo.cjs#L189) held a real, authenticated owner-only page-two response containing the same prediction in `processing`. It verified that the actual worker completed and the detail displayed completion before releasing the response. The row then displayed `Completed` without a manual refresh, and the page remained page two, with one row, Previous enabled and Next disabled.
- Session isolation — The [same run](../../app/tests/browser/test_prediction_demo.cjs#L264) released held authenticated detail and history from the previous account after sign-out and a second account's successful sign-in. The second account's own history remained visible, and the old detail and history did not render.
- The three-file delta addresses the approved finding. No new actionable findings were identified.

## Acceptance-criteria coverage

| Criterion | Fresh evidence | Assessment |
|---|---|---|
| Submit multipart image and exact registry version | Chromium exercised real upload, selection across a changed default and exact persisted package identity. | Satisfied |
| Pending, failed, completed and needs-review states | Chromium exercised all five states. Page-two overlap verified detail and history convergence after terminal completion. | Satisfied |
| Safe errors and no-default admission | Scoped API and registry tests exercised cleanup, stable unavailability, first-default configuration and pre-default operator validation. Chromium exercised invalid and oversized uploads, rate feedback, terminal failure, stale selection and uncertain submission copy. | Satisfied |
| Persisted model identity, score, threshold and label | Chromium compared the four values against real API reads from the isolated worker run. | Satisfied |
| Owner-only history and backward-compatible API reads | Scoped API tests exercised regular and administrator history, owner-only offset, and unchanged detail authorization. Chromium checked another owner was excluded and preserved the requested page during history reconciliation. | Satisfied |
| Browser coverage, narrow layout, session cleanup and no unsupported explainability | Chromium exercised keyboard use at 320 px, delayed authenticated reads across sign-out, and inactive-session cleanup. The remediation changes the history response handling and leaves existing result wording intact. | Satisfied |

## Checks run

- `git rev-parse HEAD`, `git merge-base HEAD refs/remotes/origin/master`, `git hash-object -- <path>`, `git diff --cached --exit-code`, and `git status --porcelain=v1 --untracked-files=all` confirmed subject and report identity. The exact manifests and the retained prior source reads established the three-file remediation delta.
- `node app/tests/browser/test_prediction_demo.cjs` passed in Chromium 158.0.8127.89 using installed Chrome at `C:/Program Files (x86)/Google/Chrome/Application/chrome.exe`, `NODE_PATH=D:/VDDAI-local/r2-01-coder/browser/node_modules`, the pinned Python executable under `D:/VDDAI-local/r2-02-coder-1796304369/python/`, and an isolated loopback browser fixture in a temporary directory.
- `D:/VDDAI-local/r2-02-coder-1796304369/python/python.exe -m pytest -q --noconftest -p no:cacheprovider --basetemp <disposable-review-dir>/pytest app/tests/test_demo.py app/tests/test_prediction_api.py app/tests/test_prediction_demo_registry.py app/tests/test_registry_v2_migration.py` passed all 64 tests in 63.36 seconds with test mode and disposable SQLite.
- `node --check app/demo/assets/predictions.js`, `node --check app/tests/browser/test_prediction_demo.cjs`, `git -c core.safecrlf=false diff --check`, and per-new-file `git -c core.safecrlf=false diff --no-index --check -- NUL <path>` reported no whitespace or syntax issues.
- `D:/VDDAI-local/r2-02-coder-1796304369/python/python.exe -B scripts/validate_docs.py` passed before publishing this report. Validation after publication is recorded with the re-review result.

## Checks not run by Reviewer

- The Coder reran the full gate against isolated PostgreSQL 16. `D:/VDDAI-local/r2-02-history-remediation-1796305938/canonical.log` records 688 passed, zero skips and three known SQLite adapter warnings. The Coder's `browser-before.log` records the old client timing out on page-two convergence. The independent re-review reran the final browser and scoped API and registry tests.
- Other browser engines, hosted CI, live staging, and independent QA were outside re-review.

## Ordered remediation handoff

No open findings remain. Independent QA can use the exact subject below.

## Residual risks and assumptions

- The follow-up history read depends on the in-flight read settling. A failed follow-up shows the existing manual refresh message. Independent browser evidence used Chromium and a loopback fixture.
- History still uses the existing newest-first offset pagination. Concurrent submissions can change page contents.
- Documentation synchronization remains sequenced after independent QA.

## Exact reviewed file blobs

```text
9ab2e438a5069d6f7555845314f3086e1f17aca2  app/api/routes/prediction.py
54f2ea34517e0c917d50a811d76a8c0197585af6  app/demo/assets/demo.css
b06a53c44c28692cf968da492038a232e15ede81  app/demo/assets/demo.js
2bc6d04bd83ce3cf6c4c90cd68ab7755f87c85b9  app/demo/assets/predictions.js
be10c7e45e92cde386e74efa097f52afa5cee349  app/demo/index.html
faa3ef2f5acae357b842cd40cf5248cab09a0abb  app/services/promoted_model_resolver.py
0380fdd7b0566d42006bd6bd4ee29aa074f7202f  app/services/registry_maintenance.py
fca05cf6f6f0b2cb317431d832f0fb3b0edf422c  app/services/registry_v2.py
51c422f63e64d813d0b3b3edd70ef37852e4136a  app/tests/browser/prediction_demo_fixture.py
f9500848adb142bc5f6e01852b2edd5ba221046a  app/tests/browser/test_prediction_demo.cjs
8a033634102739f5cd91223af8f58ebc99d86dbb  app/tests/test_demo.py
aa4e4cf79148344b99dfc63084ce971e8fc78302  app/tests/test_prediction_api.py
10de2682d21f4f9a8b2156949a790fa1629d4e34  app/tests/test_prediction_demo_registry.py
fe1067ffffc866c6c933cca187e67db2bd4663d1  app/tests/test_registry_v2_migration.py
```

## Process-learning evidence

- Observation — The maintained Chromium test now exercises interacting job detail and history requests on a non-first page.
- Evidence — `VDDAI-REV-001`, the before and after browser logs and the independent Chromium rerun.
- Impact — The same scenario verifies status freshness, page preservation and the normal result flow.
- Recurrence — first observed in R2-02.
- Candidate improvement — None.
- Authority note — This evidence does not authorize a skill or workflow change.
