# Security Documentation

| Document | Scope |
|---|---|
| [threat-model.md](threat-model.md) | Threat analysis, trust boundaries, threats and mitigations/status |
| [security-controls.md](security-controls.md) | Implemented controls: authn/authz, secrets, egress, headers/CSRF, rate/budget polarity, audit, prompt-log privacy |
| [security-limitations.md](security-limitations.md) | Accepted risks, known limitations, deferred hardening, conditions for re-review |
| [../SECURITY.md](../SECURITY.md) | Policy: vulnerability reporting, supported versions, security philosophy, disclosure |
| [devsecops/PIPELINE.md](devsecops/PIPELINE.md) | CI security pipeline (gitleaks/semgrep/OSV/trivy/license gates) |
| [devsecops/RELEASE_CHECKLIST.md](devsecops/RELEASE_CHECKLIST.md) | Release security checklist |
| [devsecops/BACKUP_RESTORE.md](devsecops/BACKUP_RESTORE.md) | Backup/restore security policy note |
| [devsecops/SECURITY_RECONCILIATION.md](devsecops/SECURITY_RECONCILIATION.md) | Historical security wording reconciliation record |
| [../development/CREDENTIAL_ROTATION.md](../development/CREDENTIAL_ROTATION.md) | KEK rotation runbook (approval gates pending; key frozen on v1) |
| [../compliance/](../compliance/) | Compliance/privacy/legal operational docs (retained) |

Architecture-level security roles, boundaries, and fail-polarity summary: [`../architecture/11-security-architecture.md`](../architecture/11-security-architecture.md). Authentication/authorization low-level design: [`../design/authentication-and-authorization/README.md`](../design/authentication-and-authorization/README.md).

Legal/trust surfaces remain in [`../legal/`](../legal/) and [`../compliance/`](../compliance/); they are preserved separately from engineering security docs.
