"""Services-owned ledger + credential-broker seams (same-process cutover home).

Ownership: the append/compile implementations live in
``tollms.services.ledger.seams``; the ``api`` internal routers stay thin
HTTP wrappers (routes, request/response models, N-01 caller gates).
Dependency direction is api -> services, never the reverse.
"""
