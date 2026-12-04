# ADR 0018 — Owner prediction feedback

- Status: Accepted
- Date: 2026-12-04
- Migration revision: `20261204_06`

## Context

An inspector needs to record a human judgment alongside a model's successful
inspection. The prediction remains the immutable record of the model result,
including the decision inputs and provenance defined in
[ADR 0005](0005-inference-result-persistence.md).

## Decision

The active account that owns a `completed` or `needs_review` prediction may
record one `normal` or `anomalous` label. Feedback access requires prediction
ownership, including when the caller is an administrator. Existing access to
prediction results follows the established authorization policy.

Store the label and UTC submission time in a separate `prediction_feedback`
row keyed by the prediction ID. A database constraint limits the stored
labels and a cascading foreign key ties the row to the prediction. The
first committed label and timestamp are immutable. A same-label retry
returns the original record. The linked prediction retains its original
model result, lifecycle, package identity, and lineage.

## Consequences

- The additive migration preserves existing predictions and starts with an
  empty feedback table. Downgrade can remove an empty table and refuses a
  populated table.
- The demo supports one label per prediction. A correction workflow, dataset
  export, and use of human labels in training require separately scoped work.
- Feedback submission has no effect on serving, model promotion, worker
  scheduling, or training.
