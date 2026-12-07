# ADR 0019 — Private staging alert delivery

- Status: Accepted
- Date: 2026-12-08

## Context

The pilot needs verified external alert delivery. An available HTTPS API can
still accept work while the prediction worker is unavailable. The local
monitoring overlay evaluates API, worker, database, model and queue health.
Staging has its own immutable launcher and network.

## Decision

Add opt-in Prometheus and Alertmanager services to the staging launcher.
Prometheus scrapes the existing private API and worker listeners and evaluates
the shared alert rules. Both monitoring services use digest-pinned images and
private Compose service addresses. Caddy remains the public ingress.

Alertmanager sends firing and recovery email to one operator-approved
destination through an authenticated TLS SMTP relay. The host operator owns
the relay settings and the protected password file. Notifications include
the alert name, state, severity and runbook reference.

## Consequences

The operator confirms real receipt of a staging delivery test before
closing the alert gate. A full outage of the staging host or its monitoring
processes needs a separate off-host check. Prometheus retains aggregate
samples for up to seven days with a size limit, and monitoring state uses its
own volumes. A rollback restores the previous staging configuration.

[Staging boundary](0014-single-host-staging-environment.md) ·
[Private metrics](0015-private-observability.md) ·
[Operator runbook](../engineering/monitoring-runbook.md#staging-alert-delivery)
