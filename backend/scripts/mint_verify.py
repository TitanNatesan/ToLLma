"""Mint a fresh email-verification token for an existing user (e2e helper).

Usage:
    docker compose exec -T backend python scripts/mint_verify.py user@example.com

Contract (frontend/e2e/org-validation.spec.ts verifyUiUser):
    - argv: one email positional.
    - stdout is exactly one line: either the literal ALREADY_VERIFIED
      (unknown user, or already verified -- never create users here) or the
      raw token, consumed by the real /verify?token= page + real API.

The token mint mirrors AuthService.issue_verification
(backend/src/tollms/api/auth/service.py:181-185): same
security.create_verification_token mint, same sha256 digest key format via
services.cache.keys.verify_email, same TTL via _verify_ttl_seconds --
minus the verification email (this helper never sends mail). The write
goes through the sync cache bridge (cache_set_sync), which owns a
separate Valkey client: the async manager's shared client is dropped in
exec contexts, so an awaited set here would silently no-op.
"""

import argparse
import hashlib
import sys

from tollms.api.auth import service as auth_service
from tollms.core import security
from tollms.db.session import SessionLocal
from tollms.services.cache import keys as cache_keys
from tollms.services.cache.manager import cache_set_sync


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("email")
    args = parser.parse_args()

    with SessionLocal() as db:
        user = auth_service.get_by_email(db, args.email)
        if user is None or user.email_verified:
            print("ALREADY_VERIFIED")
            return 0
        token = security.create_verification_token(user.id, user.email)
        digest = hashlib.sha256(token.encode()).hexdigest()
        stored = cache_set_sync(
            cache_keys.verify_email(digest),
            {"user_id": str(user.id)},
            ttl=auth_service._verify_ttl_seconds(),
        )
        if not stored:
            print("verify-token cache write failed", file=sys.stderr)
            return 1
        print(token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
