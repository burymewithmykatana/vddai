# R3-01 Zstandard remediation re-review

- Review ID `VDDAI-R3-01-IMAGE-SECURITY-20261205-R2`
- Date 2026-12-05
- Branch `codex/r3-01-image-security`
- Approved base and committed HEAD `3912c628a46828ea352129836b452d4cc187b24d`
- Exact subject `linux/amd64` image configuration `sha256:9cb7a79de01abc9f1054a80d38d74d1fc18378bc16f1e29c5806ff7bc18b54d2` from the working tree
- Previous local comparison `sha256:6acc58c2ab9822d6f15f00d079d56b98371fdfbb641a33beb5aa21e2f6cdcbb1`
- Published reference `ghcr.io/burymewithmykatana/vddai@sha256:6eb429a0048c62b36b476a7a575f34f0ca84f480d6ec23ebb876c640f436e2fd` with configuration `sha256:4380dc5b0c824c3b1f99eaa1d21a7089eef6e8c1cf325946f450cdae6de6bff8`

The [original review](2026-12-05-r3-01-image-security.md) retains SHA-256 `d91a746db2af7230e99d9edfb7d77150fcef6c759de599be14e12f7903426555`. The user explicitly approved fixing both Zstandard copies under VDDAI-REV-001. The worktree, four remediated implementation files, and complete 12-file implementation input manifest were checked against the current and preceding Coder build records. The index was empty. The earlier README, ADR, and readiness document edits refer to the previously verified local image and were reviewed as context.

## Review contract

Closure requires the Debian trixie security package and the separately bundled Pillow library to be fixed in the exact image, with signed or hashed provenance for each. The frozen preprocessing and model contracts and prior security pins apply to the new image. The matched scan must clear CVE-2026-124851 without adding a HIGH or CRITICAL advisory. The security disposition on a published digest and approval for live staging remain separate release requirements. The Coder handoff and verification logs are under `D:/VDDAI-local/r3-01/security-20261205/zstd-build-20261205T164522Z`. [Root instructions](../../AGENTS.md), [application instructions](../../app/AGENTS.md), [frozen inference ADR](../decisions/0003-production-inference-contract.md), [immutable image ADR](../decisions/0012-immutable-application-image-publication.md), [staging ADR](../decisions/0014-single-host-staging-environment.md), [production readiness](../engineering/production-readiness.md).

## Verdict

**PASS** for the authorized local remediation. Both copies are verified fixed in the exact Linux/amd64 image, and frozen-model parity passed. Independent QA can proceed. The remaining release decision is open.

## Findings

No new actionable code defect or unmet acceptance criterion was identified.

| Finding ID | Severity | Status | Current evidence |
| --- | --- | --- | --- |
| VDDAI-REV-001 | NOTE | VERIFIED RESOLVED | The installed Debian library matched the signed trixie backport package payload. Pillow's libtiff links a separate verified upstream Zstandard 1.6.0. The offline scan clears CVE-2026-124851. |
| VDDAI-REV-002 | NOTE | STILL OPEN | Twelve distinct HIGHs remain. The human security owner must dispose of those advisories on the final published digest before staging. |

### VDDAI-REV-001 · Both copies fixed

The runtime pins `libzstd1=1.5.7+dfsg-1+deb13u1` inside the existing signed snapshot transaction for `20261205T000000Z`, using `/usr/share/keyrings/debian-archive-keyring.gpg`. The build log records selection from the `trixie-security` suite. Independent `sqv` verification authenticated both configured InRelease files. The signed security index identified the exact amd64 package. Its downloaded hash `23a6f8a774d5dceda5f759b4ecdcdd652dfbefbf8271912e6a7ab0ee3250dc75` matched the index, and the library inside the package matched the installed library byte for byte. CPython links that Debian library. The native version remains 1.5.7 because Debian backported the fix. Its installed shared object SHA-256 is `2b6086dc619ad12d716a5a6a6cec162b7ff9a71bd772b1d07b51751c503afefd`. `dpkg -V libzstd1` reported only two missing documentation paths excluded by the slim image. [Dockerfile, lines 62–75](../../Dockerfile#L62-L75), [Debian advisory and fixed Debian revision](https://security-tracker.debian.org/tracker/CVE-2026-124851).

The Pillow recipe checks the original source version marker before replacing it. The verified download is the upstream 1.6.0 release asset. The review independently downloaded it, computed SHA-256 `2ba599ae2a257976278e7e71e998433a387bfd18aa7b78678229fd5d84f5e9b8`, and matched the release API digest and lock. The build log confirms the archive checksum, then compiles the Pillow wheel through the existing `RUN --network=none` boundary. The repaired wheel declares SHA-256 `130953df6c8d6e960160e76de9c22c95f63340ce7bf5e163a6fa1f1bace59359`. Exact-image linkage and its native version function identify the distinct `libzstd-c8b27115.so.1.6.0` bundled with Pillow through libtiff. That shared object hashes to `38edb44f7f9a581531a73a76851967c9b44b79e54675950da830e216b6627fcc`. Safe round trips passed through CPython Zstandard and a small lossless Pillow Zstandard TIFF. These checks verify the identity and benign operation of each installed copy. [Pillow build recipe, lines 29–37](../../deploy/app-image/build-pillow.sh#L29-L37), [source lock, line 17](../../deploy/app-image/pillow-sources.lock#L17), [Pillow build isolation and wheel installation](../../Dockerfile#L30-L58), [upstream release](https://github.com/meta/zstd/releases/tag/v1.6.0).

### VDDAI-REV-002 · Release disposition remains open

Recomputed identities and advisory counts from both raw Trivy reports. On the shared 2026-12-04 snapshot recorded by the Coder, the previous image had 49 HIGH rows across 13 distinct IDs. The corrected image has 48 HIGH rows across 12 distinct IDs and zero CRITICAL rows. CVE-2026-124851 is the sole removed HIGH, with zero new HIGHs. The four original R3-01 priority IDs remain absent. The other rows retain the advisory and reachability context in the original review, including the Setuptools package-inventory qualification. The scanner still reported third-party SBOM and severity-selection warnings. The native checks cover the two Zstandard copies directly.

The human security owner should verify the current advisory evidence and conditions against the final registry digest, then record the release disposition for the 12 remaining HIGHs. The local configuration digest and same-snapshot comparison leave that decision open. [Original advisory dispositions](2026-12-05-r3-01-image-security.md#vddai-rev-002--note--open--remaining-scanner-classifications-need-digest-bound-disposition), [staging authorization and procedure](../decisions/0014-single-host-staging-environment.md).

## Acceptance coverage

| Criterion | Implementation and verification |
| --- | --- |
| Update the Debian runtime package using signed, pinned inputs | Dockerfile lines 62–75, independent signature and package-payload chain, `dpkg-query`, `dpkg -V`, installed-library hash and linkage. |
| Update the Pillow copy using verified, network-isolated inputs | Verified official archive, source lock, version check and replacement in `build-pillow.sh`, BuildKit isolation in the build log, repaired wheel record, independent linkage/version and TIFF round trip. |
| Preserve prior security fixes and frozen behavior | Native probe reconfirmed Python 3.14.10, OpenSSL 3.5.10, pip 26.3, its Certifi 2026.10.23, Mako 1.4.2, Pillow 13.0.0, and bundled Brotli 1.2.1. Eight Windows checks and 37 exact-image Linux checks passed. Fresh two-model parity equals the published reference record, including the tensor, package IDs, scores, thresholds, decisions, and lineage. |
| Substantiate the advisory change on the exact image | Raw Trivy SHA-256 and image configurations independently matched. CVE-2026-124851 cleared, 12 distinct HIGHs remain with no new HIGH, and CRITICAL remains zero. |

The four changed implementation files are `Dockerfile`, `deploy/app-image/build-pillow.sh`, `deploy/app-image/pillow-sources.lock`, and `app/tests/test_container_contract.py`. The remaining eight implementation file hashes match the preceding reviewed manifest. No API, worker, registry, migrations, models, or preprocessing code changed.

## Checks run

- `git status --short --branch --untracked-files=all`, `git rev-parse HEAD`, `git diff HEAD`, `git diff --check HEAD`, `bash -n deploy/app-image/build-pillow.sh`, and `Get-FileHash -Algorithm SHA256` on all 12 implementation files and the original report. The range, exact input fingerprints, original report hash, whitespace and Bash syntax checks passed.
- `docker image inspect --format '{{.ID}} {{.Architecture}} {{.RepoDigests}}' <patched-config> <previous-config> <published-reference>` returned the three expected amd64 configuration IDs. The published reference was the only image with a repository digest.
- In a disposable read-only container using the exact replacement, downloaded both snapshot InRelease files into a bounded tmpfs. Ran `sqv --keyring /usr/share/keyrings/debian-archive-keyring.gpg --output <verified-Release> --cleartext <InRelease>` for each. Verified security `main/binary-amd64/Packages.xz` against that Release, verified the exact named amd64 package against its index stanza, and compared its native library payload to the installed library after decoding the package with `dpkg-deb --fsys-tarfile`.
- Retrieved the release metadata at `https://api.github.com/repos/meta/zstd/releases/tags/v1.6.0` and streamed the matched vendor asset. Computed SHA-256 matched the release metadata and source lock.
- Ran `dpkg-query -W libzstd1`, `dpkg -V libzstd1`, `python /native-check.py`, `python /native-security-check.py`, and `python -m pip check` in the exact replacement with network disabled. Both native probes used read-only script mounts. The installed package identity and both native round trips passed. The previous security pins were reproduced and pip reported no broken requirements.
- Pinned Windows `python -m pytest -q -p no:cacheprovider app/tests/test_container_contract.py app/tests/test_release_image_preprocessing.py` passed **8** tests.
- Exact-image offline `python -m pytest -q -p no:cacheprovider app/tests/test_release_image_preprocessing.py app/tests/test_image_preprocessing_service.py app/tests/test_multi_model_serving.py app/tests/test_patchcore_serving.py` passed **37** tests in 40.33 seconds using read-only test mounts.
- Re-ran `python /model-parity.py` in the exact replacement with network disabled and the frozen artifacts and registry mounted read-only. Set `PYTHONPATH=/app`, `TORCH_HOME=/proof/artifacts/weights`, `OMP_NUM_THREADS=1`, and `MKL_NUM_THREADS=1`. The fresh output matched the published reference record after trimming terminal whitespace. The three stored parity JSON files also matched byte for byte. The Coder API/worker output matched its recorded SHA-256 `61d3cfef6780cd2d5b5c0f3a2d95c22546acbd779e9d5688a9db8224d22b8ca0`.
- Recomputed the raw Trivy results with Python JSON parsing and SHA-256. The replacement report hash is `aa215412f3cc31c6c5361afa7225302a6e64b048110492e95ad96d6a9507a992`. The counts and difference in IDs matched the Coder summary. Reviewed the Coder's completed canonical Windows log with 698 passes, 15 skips, and successful dependency, documentation, formatting, Alembic and Compose checks.

## Checks not run

The review reused the exact local images and raw Coder scan artifacts. A second build, a fresh Trivy invocation, another full Windows or strict PostgreSQL run, an independent live API/worker rehearsal, ARM64, hosted CI, publication, and live staging were outside this re-review. The Coder ran the API/worker check offline. Independent re-review exercised frozen inference inside the exact image and reviewed the recorded API/worker evidence. No exploit reproduction was needed for closure.

## Handoff

1. Independent QA can use the exact replacement digest and Coder evidence folder identified above. Verify the same reviewed implementation manifest and both runtime library links before exercising the accepted behavior.
2. After QA, Documentation should update the explanatory readiness evidence and immutable-image ADR for the new digest, Debian and bundled fixes, and 12 remaining HIGHs. Keep the original review and this re-review immutable.
3. The release owner should resolve **VDDAI-REV-002** on the intended published manifest digest and record the security owner's decision. Proceed through the existing authorization and evidence gates for staging.

## Residual risks and assumptions

The working-tree image configuration has no published registry digest. The local scan comparison uses a fixed database snapshot to isolate the change. It does not establish the status of later advisories, staging dependencies, or the staging host. No residual risk was accepted.

## Process-learning evidence

- **Observation** The patched Debian package retains native version 1.5.7, so a version-only check cannot demonstrate that it carries the distribution backport.
- **Evidence** VDDAI-REV-001, the signed trixie-security index, the exact Debian package payload match, and the separate Pillow linkage probe.
- **Impact** Comparing the signed package payload to the installed library proves the distro backport independently of the upstream version string and the wheel's source lock.
- **Recurrence** First observed for this advisory in the remediation re-review.
- **Candidate improvement** Record the distribution package revision and native library version together when reviewing a backport.
- **Authority note** This evidence is advisory and authorizes no workflow or skill change.
