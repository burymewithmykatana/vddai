# Architecture Decision Records

ADRs are durable architecture decisions. Accepted ADRs are authoritative unless
their status or an amendment explicitly says otherwise.

| ADR | Status | Decision |
|---|---|---|
| [`0001`](0001-product-and-data-strategy.md) | Accepted | Product and data strategy |
| [`0002`](0002-anomaly-baseline-and-pytorch-data-contract.md) | Accepted; amended | Anomaly baseline and PyTorch data contract |
| [`0003`](0003-production-inference-contract.md) | Accepted; amended | Production inference contract v1 |
| [`0004`](0004-production-model-package-loader.md) | Accepted; amended | Production model-package loader |
| [`0005`](0005-inference-result-persistence.md) | Accepted; amended | Auditable inference-result persistence |
| [`0006`](0006-queryable-experiment-ledger.md) | Accepted | Queryable local experiment ledger |
| [`0007`](0007-controlled-model-registry.md) | Accepted | Controlled local model registry |
| [`0008`](0008-registry-selected-production-package.md) | Accepted | Registry-selected production package |
| [`0009`](0009-durable-image-storage-boundary.md) | Accepted; amended | Durable prediction-image storage boundary |
| [`0010`](0010-database-backed-prediction-reliability.md) | Accepted | Database-backed prediction reliability |
| [`0011`](0011-database-backed-prediction-admission.md) | Accepted; amended | Database-backed prediction admission and resource guardrails |
| [`0012`](0012-immutable-application-image-publication.md) | Accepted; amended by ADR 0014 | Immutable application image publication |
| [`0013`](0013-temporary-ecdsa-audit-exception.md) | Superseded by ADR 0016 | Temporary ECDSA dependency-audit exception |
| [`0014`](0014-single-host-staging-environment.md) | Accepted | Reproducible single-host staging environment |
| [`0015`](0015-private-observability.md) | Accepted | Private service metrics |
| [`0016`](0016-hs256-jwt-provider-and-strict-audit.md) | Accepted | HS256 JWT provider and strict dependency audit |
| [`0017`](0017-bounded-multi-model-serving.md) | Accepted | Bounded multi-model serving |
| [`0018`](0018-owner-prediction-feedback.md) | Accepted | Owner prediction feedback |
| [`0019`](0019-private-staging-alert-delivery.md) | Accepted | Private staging alert delivery |

Create the next zero-padded number for a new decision. Preserve historical
context, record consequences, and mark replaced decisions as superseded rather
than deleting them.
