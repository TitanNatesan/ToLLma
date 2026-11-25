# ADR-10 — No Kubernetes, no service mesh until evidence

Status: CONFIRMED (2026-11-25).

- Evidence: single team/region, local-first story; Compose already encodes health/limits/bindings.
- Decision: Compose + per-service healthchecks + caps; revisit on autoscaling or multi-region need. Topology detailed in ADR-14.
