# ToLLma Security Policy

> The Open Source AI Gateway for Models and Agents.

## Reporting a Vulnerability

- **Do not open a public issue** for suspected vulnerabilities.
- Contact the maintainers privately: use GitHub **Private vulnerability reporting** on the Security tab, or email the maintainer with `[SECURITY]` in the subject line (set the canonical contact when the repository org is finalized).
- Include: affected version/commit, reproduction steps, impact assessment, and any suggested mitigation.
- Expect acknowledgment and triage prioritized by severity; we coordinate disclosure timing with you before any public advisory.

## Supported Versions

Only the latest `0.1.x` release line receives security fixes. There are no LTS branches. If you self-host, track the default branch and apply updates promptly — especially auth, session, gateway, and credential changes.

## Philosophy

- **Deny by default**: unauthenticated requests get 401; unauthorized/unverified access gets 403 (including `EMAIL_VERIFICATION_REQUIRED` and `ACCOUNT_PENDING_DELETION` gates); cross-owner/org access returns 404 (no existence oracle).
- **Secrets stay secret**: API keys are stored as SHA-256 hashes (shown once); provider credentials and prompt-log bodies are encrypted at rest (versioned Fernet KEK envelopes), masked in every response, never cached or logged; credential material is exchanged via single-use server-side refs.
- **Fail safe on money**: budgets fail closed while readable (hard cap, no overage); ledger writes fail closed; Rust edge spend snapshot/fallback failures fail closed (503); rate windows fail open on cache outage by design with Postgres cap backstop. See [`security/security-limitations.md`](security/security-limitations.md).
- **Fail safe on identity**: refresh rotation with reuse detection revokes families; login lockout and auth rate limiting blunt brute force; OAuth uses PKCE + single-use state binding; sessions live in Valkey with absolute/idle bounds and per-user cap.
- **Least exposure**: platform admins see aggregates only — never message content, prompts, attachments, or credentials; public share payloads exclude user/credential/token/cost data; tool egress validates destinations and pins DNS.
- **No fabricated trust signals**: analytics/health surfaces report unknown/not-tracked rather than inventing data.

## Documentation

- Security architecture and controls: [`security/security-controls.md`](security/security-controls.md)
- Threat model: [`security/threat-model.md`](security/threat-model.md)
- Accepted risks and limitations: [`security/security-limitations.md`](security/security-limitations.md)
- CI/security pipeline: [`security/devsecops/PIPELINE.md`](security/devsecops/PIPELINE.md)
- Release checklist: [`security/devsecops/RELEASE_CHECKLIST.md`](security/devsecops/RELEASE_CHECKLIST.md)
- KEK rotation runbook: [`development/CREDENTIAL_ROTATION.md`](development/CREDENTIAL_ROTATION.md)

## Disclosure

Once a fix ships on the default branch, we publish a brief advisory describing the issue, affected scope, and fix commit. Reporters are credited unless they request anonymity. Security posture is covered by permanent regression tests in the backend and Rust suites.
