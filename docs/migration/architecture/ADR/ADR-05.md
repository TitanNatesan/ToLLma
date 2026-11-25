# ADR-05 — REST+JSON first; gRPC only on proven need

Status: CONFIRMED (2026-11-25).

- Evidence: all hot-path payloads are already JSON-shaped dataclasses (`ApiLogEntry`, `RequestLogEntry`, `KeyContext` + `_context_to_cache` Valkey encoding `keys.py:260-297`); contracts in this stage are JSON Schema draft 2020-12 precisely so a future `proto` codegen has a source.
- Decision: versioned REST+JSON internal APIs; revisit gRPC if latency SLOs or deadline-propagation needs exceed REST.
- Open: 50ms unary SLO measurement in Stage 1 (S1-07/S1-08).
