# R3-01 application image security review

- Review ID `VDDAI-R3-01-IMAGE-SECURITY-20261205`
- Date 2026-12-05
- Approved base and committed HEAD `3912c628a46828ea352129836b452d4cc187b24d`
- Branch `codex/r3-01-image-security`
- Range `git diff HEAD` plus the five untracked implementation files. The index was empty, and all 12 reviewed input hashes matched the Coder's image build manifest.
- Replacement `linux/amd64` image configuration `sha256:6acc58c2ab9822d6f15f00d079d56b98371fdfbb641a33beb5aa21e2f6cdcbb1`
- Published reference `ghcr.io/burymewithmykatana/vddai@sha256:6eb429a0048c62b36b476a7a575f34f0ca84f480d6ec23ebb876c640f436e2fd`, with image configuration `sha256:4380dc5b0c824c3b1f99eaa1d21a7089eef6e8c1cf325946f450cdae6de6bff8`

## Review contract

Reviewed the approved local scope recorded in `D:/VDDAI-local/r3-01/security-20261205/linux-build-20261205T130346Z/implementation-handoff.txt`, the root and application agent instructions, production readiness, immutable image publication and staging, bounded model serving, and frozen inference. The approved local work covers the Python builder and runtime pins, signed Debian OpenSSL update, pip and its Certifi bundle, Mako, exact Pillow/Brotli build inputs and offline compilation, frozen-model compatibility, and image-to-image security evidence. The four priority advisory IDs are CVE-2026-31789, CVE-2026-144304, CVE-2026-102991 and CVE-2026-111497. The release decision and live staging require separate evidence and human authorization. [Root instructions](../../AGENTS.md), [application instructions](../../app/AGENTS.md), [production readiness](../engineering/production-readiness.md), [ADR 0012](../decisions/0012-immutable-application-image-publication.md), [ADR 0014](../decisions/0014-single-host-staging-environment.md), [ADR 0017](../decisions/0017-bounded-multi-model-serving.md), [ADR 0003](../decisions/0003-production-inference-contract.md).

## Verdict

**PASS** for the approved local code scope. The exact replacement clears all four priority IDs and preserves both frozen candidates on the checked inputs. Independent QA can proceed. Authoritative release identity and security disposition remain open. Hold staging pending human security disposition for the intended application digest, with Zstandard as the first remediation candidate.

## Findings

No actionable code defects or unmet acceptance criteria were identified within the approved local scope. The notes below are open at the separate release gate.

### VDDAI-REV-001 · NOTE · OPEN · Two affected Zstandard copies remain

The replacement uses Debian `libzstd1 1.5.7+dfsg-1` for CPython's `compression.zstd` and an independent, unpatched upstream Zstandard 1.5.7 from the Pillow source lock for Pillow's transitive libtiff dependency. Exact-image `ldd` checks found these two links on both the reference and replacement. The vulnerability is a streaming decompression information disclosure. Debian published the trixie fix `1.5.7+dfsg-1+deb13u1`, and upstream fixed its copy in 1.6.0. Upgrading the Debian package alone leaves the bundled copy present. [Source lock, line 17](../../deploy/app-image/pillow-sources.lock#L17), [runtime package selection, lines 63–70](../../Dockerfile#L63-L70), [Debian DSA 6657-1](https://lists.debian.org/debian-security-announce/2026/msg00579.html), [Zstandard 1.6.0 release](https://github.com/meta/zstd/releases/tag/v1.6.0).

No application entry point was identified that sends request data through CPython Zstandard decompression. The image validator lets Pillow identify input before filtering formats. Exact-image validation of a benign Zstandard-compressed TIFF supplied under the PNG media type returned 415 before the libtiff pixel decoder ran. Ordinary authenticated uploads therefore supplied no demonstrated path into the affected decoder. The worker still accepts already-stored bytes at its preprocessing boundary. Operator-controlled or legacy files remain conditional inputs, and changes to their handling would need separate scope. [Upload validator, lines 45–86](../../app/services/image_validation_service.py#L45-L86), [preprocessing, lines 71–103](../../app/services/image_preprocessing_service.py#L71-L103), [Pillow 13.0.0 TIFF loader](https://github.com/python-pillow/Pillow/blob/13.0.0/src/PIL/TiffImagePlugin.py#L1253-L1314).

The security owner should prioritize a separately approved update of both copies or record an explicit digest-bound release disposition. If remediated, close with installed Debian and bundled codec version or patch provenance, runtime link checks, a fresh image scan, and the same frozen preprocessing and model parity checks on the final image.

### VDDAI-REV-002 · NOTE · OPEN · Remaining scanner classifications need digest-bound disposition

Thirteen distinct HIGH advisories remain in the matched scanner snapshot, including VDDAI-REV-001. Direct evidence supports the distinctions below. Scanner HIGH is the report classification. It does not establish application reachability.

| Advisory | Exact-image evidence and scope | Fix and primary source |
| --- | --- | --- |
| CVE-2026-124851 | Debian and Pillow copies are present. The affected TIFF decoder was not invoked by the benign upload check. See VDDAI-REV-001. | Trixie `1.5.7+dfsg-1+deb13u1` and upstream 1.6.0. [Debian tracker](https://security-tracker.debian.org/tracker/CVE-2026-124851), [upstream release](https://github.com/meta/zstd/releases/tag/v1.6.0). |
| CVE-2025-47273 | Pip inventories Setuptools 70.3.0, but the installed pip tree contains the vendored `pkg_resources` fragment without `package_index`. Installed standalone Setuptools is 84.1.0, with no importable `setuptools.package_index`. The affected code was absent at both inspected locations. | Upstream rates the full package advisory Moderate and lists 78.1.1 as fixed. Retain the component-level evidence with the release disposition. [Setuptools advisory](https://github.com/pypa/setuptools/security/advisories/GHSA-5rjg-fvgr-3xxf). |
| CVE-2025-69720 | `infocmp` is installed. The advisory concerns that CLI's terminfo processing. No call from API or worker was identified. | Debian lists a fix in unstable `6.6+20251231-1` and labels trixie minor with no DSA. [Debian tracker](https://security-tracker.debian.org/tracker/CVE-2025-69720). |
| CVE-2026-119373 | Exact SQLite 3.46.1 includes FTS5. The registry uses a provisioned SQLite file and fixed queries. No service-owned FTS5 table or request-controlled FTS query was identified. | Upstream 3.54.0 and Debian unstable `3.54.1-1`. Trixie lists no DSA. [Debian tracker](https://security-tracker.debian.org/tracker/CVE-2026-119373). |
| CVE-2026-119374 | FTS5 is present. No application path was found that opens a user-supplied SQLite index and deletes from it with FTS5 secure deletion. The serving registry mount is operator-provisioned and read-only. | Upstream 3.54.0 and Debian unstable `3.54.1-1`. Trixie lists no DSA. [Debian tracker](https://security-tracker.debian.org/tracker/CVE-2026-119374). |
| CVE-2026-119379 | The exact SQLite library has session support. No application call applying SQLite changesets was found. | Upstream 3.54.0 and Debian unstable `3.54.1-1`. Trixie lists no DSA. [Debian tracker](https://security-tracker.debian.org/tracker/CVE-2026-119379). |
| CVE-2026-16742 | Debian's systemd libraries are installed. The affected `systemd-homed` service was absent and the image starts Uvicorn or the Python worker. | Debian unstable `261.2-1`. Trixie lists no DSA. [Debian tracker](https://security-tracker.debian.org/tracker/CVE-2026-16742). |
| CVE-2026-54369 | `libacl1` is installed. No API or worker call to privileged pathname ACL operations was found, and the packaged ACL tooling was absent. A local privileged caller would need separate assessment. | Debian unstable `2.4.0-1`. The tracker indicates a planned trixie point release with an ABI change. [Debian tracker](https://security-tracker.debian.org/tracker/CVE-2026-54369). |
| CVE-2026-76642 | Setuid `mount` is present. The image has no active `fstab` entries, and the service launch paths do not invoke mount helpers or post-mount hooks. | Debian unstable `2.42.3-1`. Trixie lists no DSA. [Debian tracker](https://security-tracker.debian.org/tracker/CVE-2026-76642). |
| CVE-2026-78408 | The exact `nsenter` binary exposes `--join-cgroup`. This is a credible privileged-operator conditional path. Neither serving role invokes it, and the reviewed staging launcher does not request host namespaces. Live operator practice was outside the review. | Debian unstable `2.42.4-1`. Trixie lists no DSA. [Debian tracker](https://security-tracker.debian.org/tracker/CVE-2026-78408), [util-linux advisory](https://github.com/util-linux/util-linux/security/advisories/GHSA-55fx-f4gg-cfhj). |
| CVE-2026-78409 | The scanner flags installed util-linux 2.41.5, while upstream lists affected versions from 2.42. Debian tracks the trixie source with no DSA. The image has no authorized `fstab` entry for the feature. Verify the distribution's backport status on the release subject before closing. | Debian unstable `2.42.3-1`. [Debian tracker](https://security-tracker.debian.org/tracker/CVE-2026-78409), [util-linux advisory](https://github.com/util-linux/util-linux/security/advisories/GHSA-8f2p-47x3-43mv). |
| CVE-2026-78410 | Setuid `mount` is present. Its restricted bind-mount scenario requires an authorized `fstab` entry, of which the exact image has none. | Debian unstable `2.42.3-1`. Trixie lists no DSA. [Debian tracker](https://security-tracker.debian.org/tracker/CVE-2026-78410). |
| CVE-2026-9538 | The scanner flags `perl-base`, but Perl cannot load the affected `Archive::Tar` module in the exact image. | Upstream Archive::Tar 3.10 and Debian unstable Perl `5.42.3-1`. Trixie defers the fix. [Debian tracker](https://security-tracker.debian.org/tracker/CVE-2026-9538). |

Reachability is scoped to the exact image and reviewed API, worker and staging-launcher source. It does not establish reachability or available distro fixes for the staging host, other containers, or modified operational configurations. Before staging, the security owner should verify the package and component evidence on the published digest, record conditions or exceptions for each remaining advisory, and record approval for any residual exposure. [Serving launcher](../../scripts/run_staging_compose.py#L302-L350), [registry resolver](../../app/services/promoted_model_resolver.py#L229-L289).

## Acceptance coverage

| Criterion | Implementation and evidence |
| --- | --- |
| Pin Python and separate the application build and runtime | Dockerfile lines 1–8, 35 and 60 pin Python 3.14.10 builder/slim and both manylinux stages by digest. Build log and exact-image check confirm the amd64 selection. Windows bootstrap, verification and hosted CI use Python 3.14.10 and pip 26.3. |
| Apply signed OpenSSL update and remove stale usable trust bundles | Dockerfile lines 62–74 use dated trixie and trixie-security source lists with the Debian archive keyring and explicit versions. The exact image reports OpenSSL 3.5.10, three Debian package pins at `3.5.10-1~deb13u1`, pip 26.3 and vendored Certifi 2026.10.23. The base pip and embedded ensurepip wheel are absent from the merged runtime. |
| Pin Mako and rebuild Pillow offline with the updated Brotli | Requirements pin Mako 1.4.2 and Pillow 13.0.0. Dockerfile lines 11–33 and 54–58 verify archive and tool hashes and git commit/tree IDs, disable networking for the Pillow compile, and check the repaired wheel before installation. Native inspection reports Brotli 1.2.1 bundled in the font extension and no Debian Brotli package in the exact runtime. |
| Preserve the preprocessing and serving contract | Runtime application, model files, public API, migrations and registry contracts have no diff. The four new reference tensor fixtures pass independently on both images. Re-running the parity harness for both frozen candidates produced the same tensor, model and package identities, scores, thresholds, labels and lineage. |
| Compare security evidence against the exact published reference | Both raw reports match their recorded SHA-256 and exact local image configuration IDs. With the same 2026-12-04 Trivy DB, Debian package/advisory rows fell from 93 to 0 CRITICAL and 2,437 to 48 HIGH. Python rows fell from 1 to 0 CRITICAL and 5 to 1 HIGH. All four priority IDs are absent from the replacement. |

Reviewed files are `.gitattributes`, `.github/workflows/ci.yml`, `Dockerfile`, `requirements.txt`, `scripts/bootstrap.ps1`, `scripts/verify.ps1`, `app/tests/test_container_contract.py`, `app/tests/test_release_image_preprocessing.py`, and the recipe and three locks in `deploy/app-image/`. No generated artifacts were included in the implementation range.

## Checks run

- `git status --short --branch`, `git rev-parse HEAD`, `git diff --cached --stat`, `git diff HEAD`, `git ls-files --others --exclude-standard`, `git diff --check HEAD`, `bash -n deploy/app-image/build-pillow.sh` and `Get-FileHash -Algorithm SHA256` on all 12 manifest inputs. The identity and input hashes matched, the index was empty, and whitespace and Bash syntax checks passed.
- Pinned Windows `python -m pytest -q -p no:cacheprovider app/tests/test_container_contract.py` passed 3 tests. The first invocation targeted a retained venv with a missing base interpreter. The retry used the working Python 3.14.10 executable from the Coder's final canonical log.
- `docker image inspect --format '{{.ID}} {{.Architecture}} {{.RepoDigests}}' <replacement-config> <published-reference>` matched both amd64 configurations and the published digest. The replacement has no repository digest.
- `docker run --rm --pull never --network none` with read-only `app/tests` and `pytest.ini` mounts ran `python -m pytest -q -p no:cacheprovider app/tests/test_release_image_preprocessing.py` on the reference and passed 4 tests. Running the same command with `app/tests/test_image_preprocessing_service.py app/tests/test_multi_model_serving.py app/tests/test_patchcore_serving.py` appended on the replacement passed 37 tests. A preceding replacement invocation used an incorrect extra test filename and did not collect tests.
- `docker run --rm --pull never --network none` with read-only mounts for `model-parity.py` and the fixture's `artifacts` subdirectory ran `python /model-parity.py` with `PYTHONPATH=/app` and `TORCH_HOME=/proof/artifacts/weights` on both configurations. Each JSON output matched the stored result after trimming terminal whitespace. Preliminary invocations verified that the harness rejects a v1 registry and fails closed without the configured weights cache.
- `docker run --rm --pull never --network none <replacement-config> python -m pip check` passed. Mounting `native-runtime-check.py` read-only and running `python /native-runtime-check.py` on the same image reproduced the runtime JSON. Offline `ldd`, `dpkg-query -W`, `nsenter --help`, Perl module-load, SQLite compile-option, pip package-tree, and benign TIFF probes supplied the reachability observations.
- `Get-FileHash -Algorithm SHA256` on both Trivy reports matched the comparison manifest. Independent Python JSON aggregation reproduced both `Metadata.ImageID` values, the counts and the priority-ID list. The original scans are Coder evidence.
- Read the Coder's completed canonical Windows log, including dependency, Alembic, formatting and Compose checks with 697 pytest passes and 15 skips. Read the earlier strict PostgreSQL 16 result with 187 passes. These suites were Coder executions.

## Checks not run

The independent review reused the exact images and the recorded scanner DB snapshot. It did not rebuild, rerun the original Trivy scans or whole Windows and PostgreSQL suites, verify ARM64, execute hosted CI, publish a new image, or access live staging. The scanner reported third-party SBOM provenance and severity selection warnings. Image-level counts do not cover every bundled native library, and the review used native probes for the identified copies. The rebuild's architecture coverage is amd64, and parity is bounded to the four image fixtures and the shared frozen-model fixture.

## Handoff

1. Proceed to independent local QA using the reviewed input manifest and exact replacement configuration. Keep the reviewed subject stable.
2. Before staging, route VDDAI-REV-001 to the human security owner first. Close via approved remediation of both copies with fresh evidence, or record the explicit release disposition against the final digest.
3. Before staging, close the VDDAI-REV-002 disposition on the intended registry digest. Re-establish exact identity, repeat advisory review using a current scanner database and runtime evidence, and confirm staging host and operator conditions relevant to the listed advisories. Follow the release and live smoke gates in ADR 0014.
4. Once QA passes, send the local version alignment to Documentation. `readme.md` lines 84 and 252 still list Python 3.14.3. [README](../../readme.md).

## Residual risks and assumptions

The local OCI revision label records the approved base because the candidate came from a working-tree build. The separately verified 12-file manifest identifies the implementation delta. The release artifact still needs a published digest and its own security disposition. Native and fixture checks assess the merged runtime filesystem. A newly built registry image, extra legacy file paths, modified runtime privileges, additional architectures, or a later advisory database can change the evidence. No risk was accepted by this review.

## Process-learning evidence

- **Observation** A distro-only finding also applied to a native library bundled inside the Pillow wheel.
- **Evidence** VDDAI-REV-001, `deploy/app-image/pillow-sources.lock`, and `ldd` for CPython and Pillow in both exact images.
- **Impact** A Debian-only version check would miss the second affected copy and could lead to an incomplete release disposition.
- **Recurrence** First observed for this advisory in the R3-01 review.
- **Candidate improvement** Future advisory dispositions could record native linkage and version or backport evidence per installed copy whenever a changed wheel bundles the same library as the operating system.
- **Authority note** This evidence is advisory and authorizes no workflow or skill change.
