"""AUTHZ cell verification suite (Part 8 module cell).

Covers the gaps named in the cell brief that the existing suites do not pin:
tombstone TTL, org-key pin, session rotation races, IP-rule spoofing via XFF,
404-oracle per surface (KB/memory/traces/tools), expired/disabled key states
(401/403/404 exact), service-token matrix, rate-limit/budget bypass attempts,
and secret redaction in responses/logs.

Hermetic: unique emails/keys per test; Valkey DB comes from the environment
(TOLLMS_TEST_DB=tollms_test_authz, VALKEY_DB=13 — note VALKEY_DB=22 from the
brief is out of range for the 16-DB Valkey, so 13 is used).

The `client` fixture MUST stay in every signature: extra TestClient(app)
instances only hit the test database while its get_db override is active.
"""

from tollms.services.api_keys import keys as key_engine  # noqa: F401 (re-export for tests)
