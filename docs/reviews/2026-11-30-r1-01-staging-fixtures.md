# R1-01 staging fixture pre-use review

- Review ID `R1-01-REV-2026-11-30-001`
- Date 2026-11-30
- Task [R1-01 — Verify existing ResNet-18 KNN serving](https://app.notion.com/p/4250ab50ef678188b9afd1e89c0b1141)
- Scope Local smoke runner and focused tests before staging use.
- Subject Branch `codex/r1-01-verify-resnet-serving` in `D:/VDDAI-local/r1-01-verify-resnet-serving`. Base, HEAD, local `master`, and merge base all resolve to `0b88ed7b24c43850cfafb48a90094886e68b21ab`. The committed range and index were empty, and there were no untracked files at entry. The complete implementation under review comprises two unstaged files.

| Reviewed file | SHA-256 |
| --- | --- |
| [`scripts/smoke_staging.py`](../../scripts/smoke_staging.py) | `BFBE1BBFA9075025E01E2F4099D8D760569F167FD47BAB530222765D6193291B` |
| [`app/tests/test_smoke_staging.py`](../../app/tests/test_smoke_staging.py) | `3A9EA70C7BDD624B4CAD0DF4EDF1B2534024967600213A0AF548939FF9862553` |

## Contract sources

The R1-01 task requires proof of the existing Week 5–9 pipeline against the current immutable candidate. This includes package checksums, worker readiness, authenticated normal and anomalous inputs through HTTPS, and persisted lineage. The Planner handoff in the task chat and the human's subsequent `proceed` approve the local implementation. The handoff requires paired optional fixture arguments, one bounded approved PNG from outside the repository, validation before networking, upload of the same checked bytes, and preservation of the generated probe and existing receipt schema. It requires zero uploads on invalid files, checksum mismatches, and unresolved prior runs. Operator evidence binds each receipt and fixture hash to the observed deployment. [R1-01 task](https://app.notion.com/p/4250ab50ef678188b9afd1e89c0b1141)

The review used the repository and application instructions, documentation source-of-truth index and catalog, current staging smoke guide, accepted staging ADR, and executable prediction and preprocessing contracts. The staging guide defines the existing ownership checks, supervised deadline, protected pending reservation, and operator reconciliation. [Repository instructions](../../AGENTS.md), [application instructions](../../app/AGENTS.md), [documentation index](../README.md), [catalog](../catalog.yaml), [production readiness](../engineering/production-readiness.md), [ADR 0014](../decisions/0014-single-host-staging-environment.md), [prediction schema](../../app/schemas/prediction.py), [image preprocessing](../../app/services/image_preprocessing_service.py)

## Verdict

**CHANGES REQUIRED.** `VDDAI-REV-001` leaves the local runner ineligible for QA and staging submissions. The independent review covers the runner only. The live R1-01 evidence remains pending.

## Findings

### VDDAI-REV-001 · MEDIUM · Preflight accepts a PNG whose pixels cannot be decoded

- **Status** OPEN
- **Location** `scripts/smoke_staging.py` lines 200–211. [Fixture loader](../../scripts/smoke_staging.py)
- **Evidence** Pillow's `Image.verify()` checks PNG chunk integrity without decoding the compressed pixels. A generated 8×8 RGB PNG with an invalid IDAT payload, recalculated chunk CRC, and matching whole-file SHA-256 passed the fixture loader and application ingress validation. The shared inference preprocessing rejected those same bytes with `ImagePreprocessingError`. The experiment called the loader and services directly without using the network, storage service, or prediction database. [Ingress validation](../../app/services/image_validation_service.py), [shared preprocessing](../../app/services/image_preprocessing_service.py)
- **Impact** A matching digest proves byte identity. It can correspond to a file already invalid when the digest was recorded. This file can reach authentication and the upload path and could create a pending prediction and stored image before inference fails. The fixture preflight would miss an invalid input that the plan requires it to reject locally.
- **Required action** After the existing format, byte limit, pixel limit, SHA-256, and structural integrity checks, confirm the same in-memory bytes decode successfully within the existing supervisor deadline. Report a decode failure as `invalid_fixture_png` in preflight. Keep upload input as the original byte sequence.
- **Closure check** Add a regression with a correctly hashed PNG whose chunk integrity validates and whose pixel decoding fails. Assert `stage=preflight`, `error_code=invalid_fixture_png`, no request, and no pending reservation. Repeat the positive unchanged-byte and generated-probe tests and the canonical verification gate.

## Acceptance criteria and evidence

| Local criterion | Review result |
| --- | --- |
| Optional paired fixture arguments and safe failure for absent, invalid, oversized, or mismatched input | Partial. Existing focused tests cover missing options, non-hex digest, nonmatching digest, outside-repository path enforcement, missing or empty file, non-PNG bytes, and both configured limits. A digest-matched PNG with invalid image data passes preflight as described in `VDDAI-REV-001`. |
| Upload exactly the checked bytes | Covered. The fixture is read once into immutable bytes. The mocked upload checks the multipart payload after replacing the source file between preflight and login. |
| Check image dimensions throughout readback | Covered. Polling, the fresh owner read, and owner history all receive the exact verified width and height and enforce PNG format. The fixture test exercises non-square dimensions and rejects a size mismatch. |
| Preserve old entry points, safe reporting, and cleanup behavior | Covered in the reviewed scope. The default generator remains 64×64. Tests cover owner isolation, TLS verification, final identity, persisted readback, process deadlines and interruption, durable pending records, and recovery. The protected `run.json` adds a normalized fixture SHA-256 for fixture mode and joins to the v2 receipt by `run_id`. Generated runs omit that field, and the existing recovery reader accepts both shapes. Fixture contents and path stay out of both records. |
| Reuse existing application and model contracts | Covered by the exact diff. Application code, model and registry, package loading, and serving, persistence, and infrastructure contracts are outside the two-file change. |
| Bind the live normal and anomalous receipts to the observed candidate and verify persisted lineage | Pending separately authorized staging validation. A local mocked receipt cannot establish live deployment identity, actual package checksums, a ready worker, or completed and persisted predictions. |

## Checks run

- Confirmed exact scope and digests with `git status --porcelain=v1 --untracked-files=all`, `git diff --cached --quiet`, `git rev-parse HEAD master`, `git merge-base HEAD master`, `git diff --check`, and `Get-FileHash -Algorithm SHA256 -LiteralPath scripts/smoke_staging.py,app/tests/test_smoke_staging.py`. Inspected the complete two-file `git diff -- scripts/smoke_staging.py app/tests/test_smoke_staging.py`.
- Ran `& 'D:/VDDAI-local/r101-runtime/python.exe' -m pytest -q -p no:cacheprovider --basetemp D:/VDDAI-local/r1rev11030 app/tests/test_smoke_staging.py` with `ENVIRONMENT=test`, `DATABASE_URL=sqlite:///:memory:`, `VDDAI_TEST_POSTGRES_DATABASE_URL` cleared, and `PYTHONDONTWRITEBYTECODE=1`. Result **98 passed**.
- Ran `& 'D:/VDDAI-local/r101-runtime/python.exe' -m black --check scripts/smoke_staging.py app/tests/test_smoke_staging.py`. Both files passed.
- Ran `& 'D:/VDDAI-local/r101-runtime/python.exe' scripts/validate_docs.py` before adding the report. It passed with 28 canonical documents and 90 Markdown files.
- Ran the in-memory corruption check through `& 'D:/VDDAI-local/r101-runtime/python.exe' -` with the same test environment. Generated an RGB PNG with `Image.new("RGB", (8, 8))`, replaced the first IDAT payload with equal-length zero bytes, recalculated its CRC with `zlib.crc32`, and passed `hashlib.sha256(modified).hexdigest()` with a file in an external temporary directory. `_load_fixture` returned the exact bytes and dimensions; the ingress validator accepted them, and shared preprocessing rejected them.

## Checks not run

- The Coder reported a passing canonical verification, with 575 passed and 7 skipped, and a passing Compose configuration check. The Reviewer independently ran the focused tests and checks above. Docker daemon access was unavailable in the implementation environment.
- Authenticated SSH, deployment, real HTTPS test submissions, staging database or artifact inspection, account provisioning, and cleanup were outside this review. The candidate to prove is `ghcr.io/burymewithmykatana/vddai@sha256:5156998477ddc798e4bcea8ebb33329ab10d03ec71321eb185b9d3611da64470`. Last authenticated evidence supplied with the handoff observed a different deployed revision, `1b9f616` on 2026-11-28. Public health indicates model selection. Operator access and authorization are still required to establish the current deploy and perform two live writes.

## Remediation handoff

1. Obtain human selection of `VDDAI-REV-001` under the repository workflow. [Agent workflow](../engineering/agent-workflow.md)
2. Apply the scoped loader and regression-test changes and supply the closure evidence specified above.
3. Request independent re-review of the new hashes. An eligible re-review is required before QA. Confirm that both prescribed dataset fixtures pass the final implemented preflight while retaining their declared digests.

## Residual risks and assumptions

The packet relies on the operator protecting the fixture, credentials, and state directory and authorizing the target. The live gate must independently link each distinct normal or anomalous fixture digest and receipt to the observed candidate, storage and queue evidence, and persisted prediction lineage. The same account pair and state directory require reconciliation before a second run. Preserve the historical evidence.

## Process-learning evidence

- **Observation** Format recognition, structural verification, and matching content hashes left a gap in the runner's input preflight.
- **Evidence** `VDDAI-REV-001` and the offline comparison of the fixture loader, ingress validator, and shared preprocessing.
- **Impact** The new check can distinguish corrupt input locally before spending the authorized staging submission.
- **Recurrence** First observed in this review.
- **Candidate improvement** None beyond the scoped regression and remediation.
- **Authority note** This evidence does not authorize a skill or workflow change.

