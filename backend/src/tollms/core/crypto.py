"""Fernet credential encryption with versioned KEKs (SEC-04).

Single-KEK history: key derived sha256(SECRET_KEY) -> Fernet. That key is
now KEK ``v1`` and stays the default: with no rotation configured,
``encrypt``/``decrypt`` behave exactly as before (SECRET_KEY remains the
v1 source — KEY STILL FROZEN, no prod rotation until the runbook lands).

Versioning: ``encrypt`` seals under the current KEK and stamps a JSON
envelope ``{"kid": ..., "ct": ...}``. ``decrypt`` selects the KEK by
envelope ``kid``; pre-envelope (legacy) blobs are treated as ``v1``.
During a rotation window (CREDENTIAL_KEK_PREVIOUS set), an InvalidToken
under the envelope KEK retries once against the previous KEK.

Registry env (all optional, no behavior change when unset):
- CREDENTIAL_KEKS: JSON object {kid: secret} for non-v1 KEKs.
- CREDENTIAL_KEK_CURRENT: kid sealed by encrypt (default "v1").
- CREDENTIAL_KEK_PREVIOUS: kid accepted as decrypt fallback (default none).

Never logs secrets: error messages carry only the kid id, never key
material or plaintext.
"""

import base64
import hashlib
import json
import os

from cryptography.fernet import Fernet, InvalidToken

from tollms.core.config import get_settings

ALGORITHM = "fernet"

# KEK id of the pre-rotation SECRET_KEY-derived key. Legacy (unenveloped)
# blobs and the model/migration backfill value.
DEFAULT_KID = "v1"


def _kek_registry() -> dict[str, str]:
    """Non-v1 KEK secrets from CREDENTIAL_KEKS ({kid: secret})."""
    raw = os.environ.get("CREDENTIAL_KEKS", "").strip()
    if not raw:
        return {}
    try:
        obj = json.loads(raw)
    except ValueError as e:
        raise ValueError("CREDENTIAL_KEKS is not valid JSON") from e
    if not isinstance(obj, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in obj.items()
    ):
        raise ValueError("CREDENTIAL_KEKS must be a JSON object {kid: secret}")
    return obj


def _kek_secret(kid: str) -> str:
    if kid == DEFAULT_KID:
        return get_settings().secret_key
    try:
        return _kek_registry()[kid]
    except KeyError:
        raise ValueError(f"unknown credential key id: {kid}") from None


def _fernet_for(kid: str) -> Fernet:
    digest = hashlib.sha256(_kek_secret(kid).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def current_kid() -> str:
    """KEK id new writes seal under (default v1 = no behavior change)."""
    return os.environ.get("CREDENTIAL_KEK_CURRENT", "").strip() or DEFAULT_KID


def previous_kid() -> str | None:
    """KEK id accepted as a decrypt fallback during a rotation window."""
    return os.environ.get("CREDENTIAL_KEK_PREVIOUS", "").strip() or None


def _split(token: str) -> tuple[str, str]:
    """(kid, fernet_ct): envelope-aware; legacy blobs -> (v1, token)."""
    try:
        obj = json.loads(token)
    except ValueError:
        return DEFAULT_KID, token
    if (
        isinstance(obj, dict)
        and isinstance(obj.get("kid"), str)
        and isinstance(obj.get("ct"), str)
    ):
        return obj["kid"], obj["ct"]
    return DEFAULT_KID, token


def kid_of(token: str) -> str:
    """KEK id that sealed this blob without decrypting (legacy -> v1)."""
    kid, _ = _split(token)
    return kid


def needs_reencrypt(token: str) -> bool:
    """True when the blob was sealed under a non-current KEK."""
    return kid_of(token) != current_kid()


def encrypt(plaintext: str, *, kid: str | None = None) -> str:
    active = kid or current_kid()
    ct = _fernet_for(active).encrypt(plaintext.encode()).decode()
    return json.dumps({"kid": active, "ct": ct})


def decrypt(token: str) -> str:
    kid, ct = _split(token)
    try:
        return _fernet_for(kid).decrypt(ct.encode()).decode()
    except InvalidToken as exc:
        prev = previous_kid()
        if prev is not None and prev != kid:
            try:
                return _fernet_for(prev).decrypt(ct.encode()).decode()
            except InvalidToken:
                pass
        raise ValueError("cannot decrypt credentials") from exc


def mask(value: str) -> str:
    """Show only the last 4 chars: ****abcd."""
    if len(value) <= 4:
        return "****"
    return "****" + value[-4:]
