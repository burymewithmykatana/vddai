# VDDAI R2-01 independent re-review

- Review ID — VDDAI-R2-01-REV-2026-12-03-R2
- Date — 2026-12-03 (Asia/Tehran)
- Task — [Build authenticated demo UI and model catalog](https://app.notion.com/p/4250ab50ef6781d8873cfcffca083193)
- Prior review — [VDDAI-R2-01-REV-2026-12-03](2026-12-03-r2-01-demo-catalog.md)
- Worktree — `D:/Codes/visual-defect-ai-backend-r2-01`
- Branch — `codex/r2-01-demo-catalog`
- Base and merge base — `dbc683c2582ac8cb6af95a1a4b1a374f2a62bbb6`
- Committed HEAD — `cdce9c92b0e1124f3217728179c048c1a993307e`
- Exact implementation subject — The single base-to-HEAD commit plus two unstaged files. The worktree Git blob for `app/demo/index.html` is `9d6da4922f94e9280f6cf6bd877b23413016abe9`. The worktree Git blob for `app/tests/test_demo.py` is `a7294049b633eb9ead669965d85ab181f5bd3dbb`. The index has no changes. The untracked reports are audit evidence outside the implementation subject.
- Review boundary — The owner selected `VDDAI-REV-001` for remediation. This re-review examines that two-file change and carries forward evidence for the rest of the reviewed base-to-HEAD implementation. The base-to-working-tree implementation spans the same ten files as the original review. The prior report's SHA-256 is `C0FD5A4C549BEE1E3CBC01DF4029BD18FED75F176C3E8CD57AC47E4977E74167`.

## Contract sources and acceptance criteria

The Notion task requires a maintainable sign-in and session experience, model metadata and selection, responsive and accessible states, and reuse of business logic. The owner-approved R2-01 scope covers same-origin `/demo`, its in-memory browser session, and authenticated `GET /models`. The catalog exposes the configured environment's bounded approvals and a nullable default from one read-only registry snapshot. Upload, polling, results, history, and feedback are later tasks. The application instructions and ADR 0016 govern authentication and active-user checks. ADRs 0008, 0011, and 0017 govern registry and admission behavior. The original review records the approved R2-02 deferral for reconciling the pre-existing explicit-version admission behavior when the default is unset. [Repository instructions](../../AGENTS.md) · [Application instructions](../../app/AGENTS.md) · [Workflow contract](../engineering/agent-workflow.md) · [ADR 0008](../decisions/0008-registry-selected-production-package.md) · [ADR 0011](../decisions/0011-database-backed-prediction-admission.md) · [ADR 0016](../decisions/0016-hs256-jwt-provider-and-strict-audit.md) · [ADR 0017](../decisions/0017-bounded-multi-model-serving.md)

## Verdict

**PASS.** The sole prior finding is verified resolved and no new actionable findings were identified. The exact worktree subject recorded above is eligible for independent QA. The original committed HEAD by itself still reproduces the failure.

## Findings

### VDDAI-REV-001 — MEDIUM — Browser blocks email addresses accepted by the sign-in API

- Status — **VERIFIED RESOLVED**. This was the only finding in the prior review.
- Location — `app/demo/index.html:23–26` and `app/tests/test_demo.py:34–44`. [Demo email input](../../app/demo/index.html#L23) · [Shell regression](../../app/tests/test_demo.py#L34)
- Change and impact — The labeled required text field requests an email keyboard and username autofill. It disables autocapitalization and spellcheck. The existing form handler posts to the existing login endpoint, whose `EmailStr` schema validates the address. Accounts the API accepts can complete sign-in, and an empty field still gets native validation. [Form handler](../../app/demo/assets/demo.js#L153) · [Login schema](../../app/schemas/user.py#L19)
- Fresh closure evidence — Chrome `158.0.8127.89` used independently registered disposable accounts. The API registered an ordinary address and an address with a non-ASCII local part with `201` and authenticated both directly with `200`. With the committed HEAD HTML, Chrome reported `typeMismatch` and Enter sent zero login requests for the internationalized address. With the working-tree HTML, Enter authenticated both accounts and rendered the real `GET /models` response with its default selected. Keyboard sign-out restored focus to email. Empty required inputs focused the missing field and sent no request. The real login endpoint returned `401` for a wrong password and `422` for a malformed address. Both cases showed the same generic feedback, cleared the password, and kept the catalog closed. An unauthenticated catalog request returned `401`.
- Remaining action — None. The checked-in shell regression verifies the served field's type, keyboard hint, autofill, and required flag. The external reviewer browser probe exercises the real behavior end to end.

## Acceptance coverage

| Criterion | Evidence | Outcome |
| --- | --- | --- |
| Same-origin sign-in and sign-out with an in-memory session | The current browser run exercised both email forms, Enter submission, real Bearer-authenticated catalog access, keyboard sign-out, focus restoration and generic sign-in feedback at a 320 CSS-pixel viewport. The prior reviewer verified the committed JavaScript's storage and reload behavior. | Satisfied |
| Session expiry, inactive users, and late responses | The prior reviewer exercised real catalog `401`/`403` responses and delayed JSON from a previous session. The relevant session handler and active-user dependency match the prior reviewed version. Current auth and catalog tests passed. | Satisfied |
| Configured-environment catalog, exact fields, and nullable default | Fresh tests cover auth, environment and slot order, response shape, nullable default and safe registry errors. The prior reviewer exercised one read-only snapshot with a competing disposable WAL writer. The endpoint and registry resolver match the prior reviewed version. | Satisfied |
| Responsive, accessible model selection and refresh | Current Chrome verified focus, keyboard form interactions and rendering with the default selected. The prior reviewer checked the 320 CSS-pixel fit, live-region semantics, keyboard selection, selection reconciliation, and empty, no-default and unavailable states. The selection code and styles match the prior reviewed version. | Satisfied |
| Preserve prediction admission and persisted identity | Fresh tests covered retained identity across default changes, retry and worker restart. The prior reviewer separately verified base-to-HEAD no-default resolver parity and explicit identity persistence. The R2-02 decision remains outside this subject. | Satisfied |
| Bounded scope and reuse | The full implementation diff covers the same ten paths as before. The remediation changes the field markup and its shell test. The feature reuses the existing login logic and the shared registry snapshot validation. | Satisfied |

## Checks run by the reviewer

`$wt` denotes the worktree above. `$proof` denotes `D:/VDDAI-local/r2-01-independent-rereview-2026-12-03`. `$py` denotes `D:/VDDAI-local/r2-01-coder/python/python.exe`. Focused pytest and both browser fixtures ran with their working directories and database files outside the worktree.

- Git identity and patch checks — `git status --porcelain=v2 --untracked-files=all`, `git rev-parse HEAD`, `git merge-base HEAD <base>`, `git log --oneline <base>..HEAD`, `git diff --cached --exit-code`, `git hash-object app/demo/index.html app/tests/test_demo.py`, `git -c core.safecrlf=false diff HEAD -- app/demo/index.html app/tests/test_demo.py`, `git -c core.safecrlf=false diff --name-status <base>` and `git -c core.safecrlf=false diff --check <base>`. `git -c core.safecrlf=false diff --check HEAD` and `git apply --check --reverse D:/VDDAI-local/r2-01-remediation-vddai-rev-001-1796298614/remediation.patch` passed. The Coder patch SHA-256 is `4F3270040A4B7E1A5DEAE212AD2F262F3150840F85E1E835216F60C3CD3E168B`. The prior report and pre-existing `test_vddai.db` retained their entry hashes.
- From `$proof`, the following focused run passed 81 tests. It emitted 83 existing warnings from the short prediction API test signing key.

  ~~~powershell
  & $py -B -m pytest -q -p no:cacheprovider -c "$wt/pytest.ini" --basetemp "$proof/pytest" "$wt/app/tests/test_demo.py" "$wt/app/tests/test_model_catalog.py" "$wt/app/tests/test_auth.py" "$wt/app/tests/test_multi_model_serving.py" "$wt/app/tests/test_prediction_api.py" "$wt/app/tests/test_prediction_admission_service.py"
  ~~~

- From `$proof`, ran the independent `rereview-server.py` and `rereview-browser.cjs` in two disposable loopback fixtures. The HEAD control served only the committed `index.html` via a scratch directory. All other application serving code matched the re-reviewed subject. The worktree case served the demo directly from the worktree. Both assertion runs produced their expected results. See `head-browser.log` and `worktree-browser.log` under `$proof`.

  ~~~powershell
  & $py -B "$proof/rereview-server.py" $wt "$proof/head" "$proof/control-html"
  node "$proof/rereview-browser.cjs" "$proof/head/origin.txt" head
  & $py -B "$proof/rereview-server.py" $wt "$proof/worktree"
  node "$proof/rereview-browser.cjs" "$proof/worktree/origin.txt" worktree
  ~~~

- From the worktree, `& $py -B -m pip check`, `& $py -B scripts/validate_alembic.py`, `& $py -B scripts/validate_python_formatting.py`, `node --check app/demo/assets/demo.js` and `& $py -B scripts/validate_docs.py` passed. Alembic reported the single head `20261201_05`. The report was also rendered using MarkdownIt and inspected.

## Coder evidence and checks omitted

- The remediation Coder handoff and its `canonical.log` report 671 tests passed, 12 PostgreSQL skips, and passing pinned dependency, docs, Alembic and changed-Python formatting checks. Its separate browser before/after logs agree with this re-review. That record is at `D:/VDDAI-local/r2-01-remediation-vddai-rev-001-1796298614`.
- This re-review used focused checks for the current remediation. The original report records the full-suite, separate PostgreSQL and image-build evidence from the original Coder. Current release-environment checks, additional browser engines, mobile keyboard behavior and screen-reader speech were outside this independent run.
- The original review supplies the browser late-response and WAL snapshot probes and the no-default parity probe. Re-review inspected the related source and reran focused regressions. No Graphify evidence was used.

## Ordered handoff

1. No remediation remains. `VDDAI-REV-001` is verified resolved.
2. Independent QA can verify the exact worktree subject above. It should carry forward the nullable-default and pinned-identity criteria. QA and Documentation produce their own evidence before the human merge decision.

## Residual risks and assumptions

- The approved R2-02 deferral still applies. ADR 0017 requires a selected default before admission, and the baseline code can admit an explicit approved version when the default is unset. The R2-01 catalog reports the null default.
- The keyboard hint was verified as a DOM attribute. The browser verification covered one Chromium build and used real disposable HTTP endpoints on loopback.
- This verdict identifies the two unstaged implementation blobs in addition to the original commit. Any subsequent implementation change requires refreshed review evidence under the workflow contract.

## Process-learning evidence

- Observation — An independent browser probe tested the API-accepted internationalized account on both sides of the HTML change and isolated the source of the mismatch.
- Evidence — `VDDAI-REV-001` and `head-browser.log` and `worktree-browser.log` under `$proof`.
- Impact — The audit establishes that the remediation restores real keyboard sign-in and preserves the required-field and safe-error behavior.
- Recurrence — first observed.
- Candidate improvement — None.
- Authority note — This evidence does not authorize a skill or workflow change.
