# Operations Documentation

Operator and developer-environment guides for the ToLLma stack. The repository ships a dev-grade Docker Compose deployment; **no production deployment exists and production cutover is NOT AUTHORIZED** (see [deployment-readiness.md](deployment-readiness.md)).

| Document | Scope |
|---|---|
| [local-development.md](local-development.md) | Prerequisites, compose startup, host ports, local dev servers, rebuilds, test invocation |
| [configuration.md](configuration.md) | Environment variables, `.env.example` source of truth, prod boot gates, inter-service wiring, sidecar config, secrets hygiene |
| [docker-and-services.md](docker-and-services.md) | Compose service map, ports, networks, volumes, healthchecks, image posture, resource caps |
| [database-migrations.md](database-migrations.md) | Alembic single-head workflow, migrate service, migration safety and rollback |
| [backup-and-recovery.md](backup-and-recovery.md) | PostgreSQL, Qdrant, Valkey, storage backup/restore procedures and recovery status |
| [troubleshooting.md](troubleshooting.md) | Diagnosis commands, readiness failures, dependency outages, common provider/KB/email issues |
| [observability.md](observability.md) | Logs, health endpoints, prompt logs/traces, Valkey counters, admin health stream, missing collector/alerting |
| [deployment-readiness.md](deployment-readiness.md) | Production status, required-for-prod checklist, release/security gates, rollback |

Related: security runbooks under [`../security/devsecops/`](../security/devsecops/) and [`../development/CREDENTIAL_ROTATION.md`](../development/CREDENTIAL_ROTATION.md); compliance operations under [`../compliance/operations/`](../compliance/operations/); legal/self-host notes under [`../legal/`](../legal/).
