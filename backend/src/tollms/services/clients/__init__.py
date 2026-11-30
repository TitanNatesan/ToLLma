"""gateway internal HTTP clients: gateway -> provider-runtime/platform/workspace seams (same-process of the split).

Every function here is contract-shaped (``docs/migration/contracts/*.schema.json``,
``docs/migration/architecture/INTER_SERVICE_CONTRACTS.md``) with a same-process
fallback that runs today's code path byte-identically. The fallback is the live
path until the owning service deploys its ``/internal/v1/*`` endpoint — each
fallback is marked ``# SEAM`` with its target endpoint, and every one is
a CUTOVER item in the S1-02 report.

Rules for this package (it is shared read-only by sibling engineers):

* services-only imports (``tollms.services.*``); never ``tollms.api`` —
  enforced by ``tests/test_services_boundary.py``.
* Fallbacks lazy-import the engine inside the function body (no import cycles,
  no startup cost) and never change semantics: same args in, same value out.
* No behavior change: HTTP branches only run when the matching ``*_BASE_URL``
  env var is set (unset in same-process), and only for endpoints the contract
  already defines. Where the contract defines no path yet, there is no HTTP
  branch — just the fallback plus a CUTOVER pointer.
"""

from tollms.services.clients import platform, provider_runtime, transport, workspace

__all__ = ["platform", "provider_runtime", "transport", "workspace"]
