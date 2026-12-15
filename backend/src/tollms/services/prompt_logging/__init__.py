"""Prompt-log capture engines (services layer).

* ``resolution`` — which logging setting governs one call (workspace pin,
  global/keys modes, zero-retention suppression), fail-closed to no-capture.
* ``capture`` — policy resolution + truncation + Fernet encryption into one
  immutable PromptLog row; never raises into generation paths.
* ``queue`` — bounded in-memory queue + background worker persisting
  encrypted payloads, with duplicate suppression on redelivery.
* ``retention`` — body expiry past per-row ``expires_at`` (metadata kept)
  plus the zero-retention retroactive pass.
"""
