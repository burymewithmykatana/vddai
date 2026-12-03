# VDDAI R2-01 independent review

- Review ID — VDDAI-R2-01-REV-2026-12-03
- Date — 2026-12-03 (Asia/Tehran)
- Task — [Build authenticated demo UI and model catalog](https://app.notion.com/p/4250ab50ef6781d8873cfcffca083193)
- Worktree — `D:/Codes/visual-defect-ai-backend-r2-01`
- Branch — `codex/r2-01-demo-catalog`
- Base — `dbc683c2582ac8cb6af95a1a4b1a374f2a62bbb6`
- Head — `cdce9c92b0e1124f3217728179c048c1a993307e`
- Scope — One committed change, inspected as a complete base-to-head diff across ten files. The supplied head matched the checked-out branch, the base was its ancestor, and the worktree was clean at review entry. This audit report is outside the reviewed implementation range.

## Contract sources and acceptance criteria

The Notion task specifies a maintainable sign-in and session experience, model metadata and selection, responsive accessible states, and reuse of business logic. The owner's approved scope in the review request limits the implementation to the same-origin `/demo`, its in-memory browser session, and authenticated `GET /models`. The catalog reads the configured serving environment's approvals and nullable default from one read-only registry snapshot and exposes the registry version, package ID, model family, and dataset category. Upload, polling, results, history, and feedback are later tasks.

The application instructions retain the existing active-user Bearer semantics. ADR 0016 retains the existing authentication contract. ADR 0017 defines bounded approvals, environment scoping, and admission-time pinning and amends the earlier registry and admission decisions. ADR 0017 says admission fails closed until a default is selected. The baseline resolver still admits an explicitly requested approved version when the default is unset. The approved R2-01 scope preserves that behavior, reports the unset default in the catalog, and leaves reconciliation for R2-02. [Repository instructions](../../AGENTS.md) · [Application instructions](../../app/AGENTS.md) · [ADR 0008](../decisions/0008-registry-selected-production-package.md) · [ADR 0011](../decisions/0011-database-backed-prediction-admission.md) · [ADR 0016](../decisions/0016-hs256-jwt-provider-and-strict-audit.md) · [ADR 0017](../decisions/0017-bounded-multi-model-serving.md) · [Workflow contract](../engineering/agent-workflow.md)

## Verdict

**CHANGES REQUIRED.** An existing account valid for the authentication API cannot sign in through the demo when the browser rejects its email address before submission. This head is ineligible for independent QA under the repository workflow. The human owner decides whether to approve remediation and, after the applicable gates, whether to merge.

## Findings

### VDDAI-REV-001 — MEDIUM — Browser blocks email addresses accepted by the sign-in API

- Status — OPEN.
- Location — `app/demo/index.html:23–24`. The browser submit handler and existing server validators are `app/demo/assets/demo.js:153–182` and `app/schemas/user.py:6–7,19–21`.
- Evidence and scenario — On the reviewed head, the disposable API registered `josé-review@example.com` with HTTP 201 and accepted the same address and password at `POST /auth/login` with HTTP 200. In Chrome `158.0.8127.89` on the same origin, the demo email field reported `validity.typeMismatch`. Submitting with Enter sent zero login requests and left the user at the sign-in view. The form's native `type="email"` validation prevents its JavaScript submit handler from reaching the existing login route for this server-supported address. The Coder walkthrough verifies sign-in with an ASCII fixture account. [Demo email field](../../app/demo/index.html#L23) · [Server email schemas](../../app/schemas/user.py#L6)
- Impact — Valid existing users with these addresses cannot access the approved catalog through the demo. The browser imposes a different account acceptance rule from the API the demo is intended to reuse.
- Required action — Let server-supported email addresses reach the existing login route while preserving the email label, suitable keyboard and autofill behavior, a required-field check, and safe sign-in feedback. Preserve the existing account and authentication policy.
- Closure check — Add a browser regression using a real fixture account with a non-ASCII local part. Confirm registration and API login succeed, keyboard form submission sends the login request, and the demo loads the authenticated catalog. Recheck ordinary email sign-in, empty required fields, safe invalid-credential feedback, and the server's unchanged authentication responses.

## Acceptance coverage

| Criterion | Implementation and evidence | Review outcome |
| --- | --- | --- |
| Same-origin demo, keyboard sign-in and sign-out, in-memory session | The HTML shell and assets use same-origin URLs and the form posts JSON to the existing login route. The independent Chrome run exercised keyboard sign-in for an ASCII account, keyboard sign-out, focus restoration, no token in browser storage or cookies, and reload reset. It also reproduced the valid internationalized account failure. The committed shell test and Coder walkthrough substantiate route wiring and ordinary credential feedback. [Demo route](../../app/api/routes/demo.py) · [Browser session](../../app/demo/assets/demo.js) · [Shell test](../../app/tests/test_demo.py) | Partial — VDDAI-REV-001 |
| Expired and inactive sessions and late responses | The browser clears credentials, selections, and model details on `401` or `403` and guards response application by request identity before and after JSON decoding. Independent Chrome used real API rejections for expired and inactive-user JWTs. A controlled delayed JSON completion from the prior session was released after sign-out and successful re-sign-in, and the current catalog survived. Coder also exercised an aborted pending refresh. [Browser session](../../app/demo/assets/demo.js#L53) · [Active-user dependency](../../app/api/deps.py#L22) | Satisfied |
| Authenticated configured-environment catalog, exact public fields, and nullable default | The endpoint reuses the active-user dependency and serving-environment mapping. The selected environment parameter comes from application settings. One `mode=ro` SQLite transaction reads default, bounded approval slots, same-environment approval evidence, and validated candidate metadata. The response maps exactly the four approved per-model fields. Independently rerun tests covered distinct staging and production views, invalid and absent credentials, unset and empty defaults, and exact catalog shape. The independent API probe committed a competing writer change between reads in a disposable WAL registry. The in-flight response stayed on its initial snapshot and the following response reflected the change. [Catalog endpoint](../../app/api/routes/models.py) · [Shared resolver](../../app/services/promoted_model_resolver.py#L204) · [Catalog tests](../../app/tests/test_model_catalog.py) | Satisfied |
| Responsive, accessible model selection, refresh and safe failures | The native labeled select, visible focus and status live regions support keyboard navigation and feedback. Independent Chrome checked 320 CSS-pixel layout, current selection and exact metadata, preservation of an approved selection, removal of a stale selection and its details, empty and no-default states, and safe error display. The browser used controlled responses for the latter edge states and PatchCore rendering. Committed API tests independently rerun for no-store `503 model_catalog_unavailable` cover missing registry, inconsistent approvals and invalid metadata. [Demo markup](../../app/demo/index.html#L33) · [Browser selection](../../app/demo/assets/demo.js#L71) · [Catalog errors](../../app/tests/test_model_catalog.py#L151) | Satisfied for model selection and catalog states |
| Prediction admission and persisted identity | The snapshot refactor preserves the branch that resolves the explicit version ahead of the default. Independent execution of the exact base and head resolvers against the same no-default snapshot matched for both approved versions, omitted version, and unapproved version. The head admission service persisted the explicit registry version, package ID, and manifest SHA-256 together. Independently rerun multi-model and prediction tests covered the admitted identity through default changes, retry, and worker restart. The diff leaves the admission service, persistence model, worker, and API response contracts outside the changed files. [Resolver](../../app/services/promoted_model_resolver.py#L186) · [Admission persistence](../../app/services/prediction_admission_service.py#L214) · [Multi-model regressions](../../app/tests/test_multi_model_serving.py) | Satisfied. ADR reconciliation is deferred to R2-02 |
| Bounded scope and maintainability | All ten changed files are the two routes, three demo assets, application wiring, public schema, shared resolver and two test modules. The UI uses the existing login route and the catalog shares resolver validation with admission. The diff adds no later workflow surfaces, schema migrations, worker changes, external frontend dependencies, generated artifacts or committed credentials. | Satisfied |

## Checks run by the reviewer

The reviewer used the supplied worktree and Python `3.14.3` with pip `26.2` and the existing pinned package paths. The runtime probes and test-created data were kept outside the repository under `D:/VDDAI-local/r2-01-independent-review-1796259302`. The symbols below stand for literal paths and the exact commits in the report header.

~~~powershell
$wt = 'D:/Codes/visual-defect-ai-backend-r2-01'
$base = 'dbc683c2582ac8cb6af95a1a4b1a374f2a62bbb6'
$head = 'cdce9c92b0e1124f3217728179c048c1a993307e'
$py = 'D:/VDDAI-local/r2-01-coder/python/python.exe'
$evidence = 'D:/VDDAI-local/r2-01-independent-review-1796259302'
$live = Join-Path $evidence 'browser-live'
~~~

- Git identity and complete patch inspection — `git status --short --branch`, `git rev-parse HEAD`, `git merge-base --is-ancestor $base $head`, `git log --oneline "$base..$head"`, and `git diff --name-status $base $head`. Inspected `git -c core.pager=cat diff --no-ext-diff $base $head` in three path groups covering all ten files (`app/api app/main.py app/schemas app/services`, `app/demo`, and `app/tests`). `git diff --check $base $head` passed. The base and head match the requested range.
- Dependency, formatting, revision graph, docs and JS checks — `& $py -B -m pip check`, `& $py -B scripts/validate_python_formatting.py --base $base --head $head`, `& $py -B -m alembic heads`, `& $py -B scripts/validate_docs.py` and `node --check app/demo/assets/demo.js` passed. Alembic reported single head `20261201_05`. The pre-report documentation check covered 29 canonical documents and 100 Markdown files.
- Focused pytest executed from the disposable evidence directory with bytecode and pytest caching disabled for the worktree:

  ~~~powershell
  & $py -B -m pytest -q -p no:cacheprovider -c "$wt/pytest.ini" --basetemp "$evidence/pytest" "$wt/app/tests/test_demo.py" "$wt/app/tests/test_model_catalog.py" "$wt/app/tests/test_multi_model_serving.py" "$wt/app/tests/test_auth.py" "$wt/app/tests/test_prediction_api.py" "$wt/app/tests/test_prediction_admission_service.py"
  ~~~

  Outcome — 80 passed. PyJWT emitted 83 warnings from the existing short prediction API test key.
- Independent API and persistence probe — `& $py -B "$evidence/review_api.py" $live $wt $base *> "$evidence/api-probe.log"` launched the exact-head app on loopback, using `ENVIRONMENT=test`, a disposable SQLite account database and a fixture-only signing key. The command also executed base/head resolver parity, explicit admission persistence, and the real endpoint WAL snapshot checks before starting the browser fixture server. All assertions in that run succeeded. Two earlier scratch runs were corrected after fixture setup errors involving WAL setup and restoration of an approval row. Their fixture errors were outside the reviewed application.
- Independent Chrome walkthrough — from `$live`, `node "$evidence/review_browser.cjs" *> "$evidence/browser-probe.log"`. The script completed its assertions in Chrome `158.0.8127.89` and reproduced VDDAI-REV-001. The session and selection checks above succeeded. The 403 and 401 came from the real endpoint using disposable fixture JWTs. The late-body check delayed decoding of a real response and substituted recognizable stale response data to detect any later UI update. The catalog transition cases used controlled browser responses where listed.

## Coder evidence inspected and independent checks omitted

- `D:/VDDAI-local/r2-01-coder/canonical.log` reports 670 passed and 12 PostgreSQL skips along with dependency, documentation, Alembic, and range formatting results. `postgres-final.log` records nine passing PostgreSQL tests and `migration-postgres.log` records three passing PostgreSQL migration tests. The earlier `postgres.log` records a migration attempt that lacked Alembic's `script_location` from its launch context. The separate migration run supplies the passing evidence for that case.
- `D:/VDDAI-local/r2-01-coder/browser/browser-verification.json` and `browser/verify-demo.cjs` describe the walkthrough for keyboard sign-in and model selection, invalid credentials, 320 px layout, session storage, failure and empty states, PatchCore, no default, stale selection, real expiry, simulated inactive state and delayed refresh, and reload. The reviewer used an independent script and fixture for the checks listed above.
- The complete canonical pytest run, disposable PostgreSQL suite, Docker image build and deployed proxy path were outside the independent checks. Coder evidence supplied the canonical suite, PostgreSQL results and image build. The independent run targeted the changed interfaces and admission invariants on disposable SQLite fixtures. Browser verification used one Chromium build and tested keyboard interaction and status semantics. Screen-reader speech, other browser engines and live staging or production were outside the run. The repository workflow assigns a separate QA gate after eligible review.

## Ordered remediation handoff

1. **VDDAI-REV-001** — After human selection of this finding, update the demo form so a valid existing internationalized address can reach the current login endpoint. This finding depends only on the demo form and browser evidence. Re-run the closure checks above, the focused demo, catalog and auth tests, and the applicable Coder gate. Return the resulting commit and browser evidence for independent re-review.
2. Request independent QA only after an eligible review of the remediation head. Carry forward the no-default parity and pinned-identity checks so the R2-02 policy decision stays outside remediation.

## Residual risks and assumptions

- The no-default admission discrepancy between ADR 0017 and the baseline is recorded under the owner's scoped R2-02 deferral. The catalog's null value and current explicit-admission behavior were both verified.
- The browser handles token expiry and deactivation when the next authenticated request is rejected. Browser sign-out clears the local in-memory session. The existing JWT policy governs server-side expiry.
- A catalog response is a point-in-time view. Approval state can change after a read. The next catalog refresh reconciles selection, and subsequent prediction admission continues to resolve and pin from its own validated snapshot.
- The review used direct sources and tests. The note on broader browser, PostgreSQL and deployment coverage reflects the disclosed evidence boundaries.

## Process-learning evidence

- Observation — The Coder walkthrough's ASCII-only account exercised ordinary keyboard sign-in and left a mismatch between native form validation and supported accounts undiscovered.
- Evidence — VDDAI-R2-01-REV-2026-12-03, VDDAI-REV-001, the independent browser probe and `D:/VDDAI-local/r2-01-coder/browser/verify-demo.cjs`.
- Impact — A valid API account could pass server tests and be unable to sign in through the demo.
- Recurrence — first observed.
- Candidate improvement — Include a server-accepted internationalized email in browser sign-in fixtures when a new UI relies on native email validation.
- Authority note — This evidence does not authorize a skill or workflow change.
