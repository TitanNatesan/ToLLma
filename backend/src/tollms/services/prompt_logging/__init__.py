"""Prompt-log capture engines (services layer).

* ``resolution`` — which logging setting governs one call (workspace pin,
  global/keys modes, zero-retention suppression), fail-closed to no-capture.
* ``capture`` — policy resolution + truncation + Fernet encryption into one
  immutable PromptLog row; never raises into generation paths.
* Sync capture only: no in-memory queue/worker — writes persist on the
  caller path via the prompt-log ledger seam (fail-open).
* ``retention`` — body expiry past per-row ``expires_at`` (metadata kept)
  plus the zero-retention retroactive pass.
"""
