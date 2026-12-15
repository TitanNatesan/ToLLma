# Open Source Documentation

Retained open-source release artifacts. These files are authoritative for license inventory/policy/SBOM and are enforced/referenced by release tooling; they are intentionally kept separate from engineering docs.

| File | Purpose |
|---|---|
| [INVENTORY.md](INVENTORY.md) | Dependency/license inventory |
| [LICENSE_POLICY.md](LICENSE_POLICY.md) | Allowed/blocked license policy (checked by `.github/workflows/trust-security.yml`) |
| [SBOM.md](SBOM.md) | Software bill of materials guidance/artifacts |
| [generate-third-party-notices.sh](generate-third-party-notices.sh) | Notices/SBOM generator helper |

See [`../DOCUMENTATION_INDEX.md`](../DOCUMENTATION_INDEX.md) and [`../security/devsecops/RELEASE_CHECKLIST.md`](../security/devsecops/RELEASE_CHECKLIST.md).
