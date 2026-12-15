# ADR-07 — Valkey Streams first; NATS only with a second consumer

Status: CONFIRMED (2026-11-25).

- Evidence: no event has two consumers today (outbound webhooks NOT FOUND, inventory §explicitly-not-found); outbox table pattern already specified per writer schema.
- Decision: PG outbox → relay → Valkey Streams; NATS JetStream only when persistence/replay/fan-out needs exceed Streams.
