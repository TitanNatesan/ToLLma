# ADR-02 — Four services logically, S3+S4 one deployable initially

Status: CONFIRMED (2026-11-25).

- Evidence: workspace↔gateway coupling is real — generation driver writes `messages` + `request_logs` + prompt-log in one commit (`services/generation.py:513-571`); compaction calls gateway summarizer; `GenerationSpec` carries 30+ cross-plane scalars (`generation.py:59-110`) precisely because rows stay in the request session today.
- Decision: logical S3/S4 boundary now (ownership + versioned internal APIs), one Python deployable until deploy cadence or team size forces the split.
- Open: split trigger metric (deploys/week or p99 blame), unchanged from audit.
