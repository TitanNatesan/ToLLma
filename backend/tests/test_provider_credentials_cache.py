"""PERF-02 decrypt cache: 120s TTL keyed (provider.id, sha256(ciphertext)).

Pure-function tests with fake provider objects — no TEST DB needed.
Covers: cache hit (no re-decrypt), ciphertext miss, provider-id miss,
invalidate after rotation/update, TTL expiry, sha256-only keys,
deepcopy-on-hit.
"""

import hashlib
import json
import re
import types
import uuid

import pytest

import tollms.services.provider_credentials as pc


@pytest.fixture(autouse=True)
def _clean_cache():
    pc._decrypted_cache.clear()
    yield
    pc._decrypted_cache.clear()


def _fake_provider(ciphertext: str, pid=None):
    return types.SimpleNamespace(
        id=pid or uuid.uuid4(),
        credentials_encrypted=ciphertext,
    )


def _patch_decrypt(monkeypatch, payloads, calls):
    """Monkeypatch pc.decrypt to count calls and serve payloads.

    payloads: dict ciphertext -> dict payload, or {"*": dict} wildcard.
    """
    def _fake(ct):
        calls.append(ct)
        if ct in payloads:
            return json.dumps(payloads[ct])
        return json.dumps(payloads["*"])
    monkeypatch.setattr(pc, "decrypt", _fake)


def test_ttl_is_120_seconds() -> None:
    assert pc._DECRYPTED_CACHE_TTL_SECONDS == 120  # backend/src/tollms/services/provider_credentials.py:44


def test_second_decrypt_hits_cache_no_redecrypt(monkeypatch) -> None:
    pid = uuid.uuid4()
    ct = "ciphertext-v1"
    provider = _fake_provider(ct, pid)
    calls: list = []
    _patch_decrypt(monkeypatch, {"*": {"api_key": "secret-123"}}, calls)

    first = pc.decrypted_credentials(provider)  # backend/src/tollms/services/provider_credentials.py:77
    second = pc.decrypted_credentials(provider)

    assert first == {"api_key": "secret-123"}
    assert second == {"api_key": "secret-123"}
    assert len(calls) == 1, f"expected 1 decrypt, got {len(calls)}"


def test_different_ciphertext_misses(monkeypatch) -> None:
    pid = uuid.uuid4()
    calls: list = []
    _patch_decrypt(monkeypatch, {"*": {"api_key": "x"}}, calls)

    pc.decrypted_credentials(_fake_provider("ciphertext-v1", pid))  # backend/src/tollms/services/provider_credentials.py:77
    pc.decrypted_credentials(_fake_provider("ciphertext-v2", pid))

    assert len(calls) == 2, f"rotation must miss, got {len(calls)} calls"


def test_different_provider_id_misses(monkeypatch) -> None:
    calls: list = []
    _patch_decrypt(monkeypatch, {"*": {"api_key": "x"}}, calls)

    pc.decrypted_credentials(_fake_provider("same-ciphertext", uuid.uuid4()))  # backend/src/tollms/services/provider_credentials.py:77
    pc.decrypted_credentials(_fake_provider("same-ciphertext", uuid.uuid4()))

    assert len(calls) == 2


def test_invalidate_drops_stale_never_served(monkeypatch) -> None:
    pid = uuid.uuid4()
    calls: list = []
    state = {"payload": {"api_key": "old-key"}}

    def _fake(ct):
        calls.append(ct)
        return json.dumps(state["payload"])

    monkeypatch.setattr(pc, "decrypt", _fake)
    provider = _fake_provider("ciphertext-v1", pid)

    assert pc.decrypted_credentials(provider) == {"api_key": "old-key"}  # backend/src/tollms/services/provider_credentials.py:77
    assert len(calls) == 1

    # Simulate KEK-rotation re-encrypt / update / register write path.
    state["payload"] = {"api_key": "new-key"}
    provider.credentials_encrypted = "ciphertext-v2"
    pc.invalidate_decrypted_credentials(pid)  # backend/src/tollms/services/provider_credentials.py:56

    got = pc.decrypted_credentials(provider)
    assert got == {"api_key": "new-key"}, f"stale served: {got}"
    assert len(calls) == 2

    # Same-id invalidation: old ciphertext key must be gone even if reused.
    old_provider = _fake_provider("ciphertext-v1", pid)
    state["payload"] = {"api_key": "old-key-again"}
    pc.invalidate_decrypted_credentials(pid)  # backend/src/tollms/services/provider_credentials.py:56
    assert pc.decrypted_credentials(old_provider) == {"api_key": "old-key-again"}
    assert len(calls) == 3


def test_invalidate_scoped_to_provider_id(monkeypatch) -> None:
    calls: list = []
    _patch_decrypt(monkeypatch, {"*": {"api_key": "x"}}, calls)
    pid_a, pid_b = uuid.uuid4(), uuid.uuid4()

    pc.decrypted_credentials(_fake_provider("ct-a", pid_a))  # backend/src/tollms/services/provider_credentials.py:77
    pc.decrypted_credentials(_fake_provider("ct-b", pid_b))
    assert len(calls) == 2

    pc.invalidate_decrypted_credentials(pid_a)  # backend/src/tollms/services/provider_credentials.py:56

    pc.decrypted_credentials(_fake_provider("ct-b", pid_b))
    assert len(calls) == 2, "other provider must stay cached"
    pc.decrypted_credentials(_fake_provider("ct-a", pid_a))
    assert len(calls) == 3


def test_ttl_expiry_redecrypts(monkeypatch) -> None:
    import time as _time

    calls: list = []
    _patch_decrypt(monkeypatch, {"*": {"api_key": "x"}}, calls)
    provider = _fake_provider("ciphertext-v1")

    real_now = _time.monotonic()
    tick = [real_now]
    monkeypatch.setattr(pc.time, "monotonic", lambda: tick[0])

    pc.decrypted_credentials(provider)  # backend/src/tollms/services/provider_credentials.py:77
    assert len(calls) == 1

    tick[0] = real_now + pc._DECRYPTED_CACHE_TTL_SECONDS + 1  # backend/src/tollms/services/provider_credentials.py:44
    got = pc.decrypted_credentials(provider)
    assert got == {"api_key": "x"}
    assert len(calls) == 2, "expired entry must re-decrypt"


def test_no_plaintext_in_cache_keys(monkeypatch) -> None:
    secret = "sk-live-super-secret-abc123"
    ct = "ciphertext-containing-secret"
    pid = uuid.uuid4()
    calls: list = []
    _patch_decrypt(monkeypatch, {"*": {"api_key": secret}}, calls)

    provider = _fake_provider(ct, pid)
    pc.decrypted_credentials(provider)  # backend/src/tollms/services/provider_credentials.py:77

    assert len(pc._decrypted_cache) == 1
    key = next(iter(pc._decrypted_cache))
    assert key[0] == pid
    expected_digest = hashlib.sha256(ct.encode("utf-8")).hexdigest()
    assert key[1] == expected_digest  # backend/src/tollms/services/provider_credentials.py:50
    assert re.fullmatch(r"[0-9a-f]{64}", key[1]), f"key digest not sha256 hex: {key[1]}"
    flat = repr(list(pc._decrypted_cache.keys()))
    assert secret not in flat, "plaintext leaked into cache key"
    assert ct not in flat or ct.encode().hex() not in flat  # ciphertext itself is not the key


def test_cache_hit_returns_deepcopy(monkeypatch) -> None:
    calls: list = []
    _patch_decrypt(monkeypatch, {"*": {"nested": {"k": "v"}}}, calls)
    provider = _fake_provider("ciphertext-v1")

    first = pc.decrypted_credentials(provider)  # backend/src/tollms/services/provider_credentials.py:77
    first["nested"]["k"] = "MUTATED"
    first["injected"] = True

    second = pc.decrypted_credentials(provider)
    assert second == {"nested": {"k": "v"}}, f"mutation leaked: {second}"
    assert len(calls) == 1


def test_delete_path_invalidation_drops_cache(monkeypatch) -> None:
    # Mirrors delete_provider after-commit invalidate
    # (backend/src/tollms/api/providers/service.py:244-245).
    calls: list = []
    _patch_decrypt(monkeypatch, {"*": {"api_key": "x"}}, calls)
    pid = uuid.uuid4()
    provider = _fake_provider("ciphertext-v1", pid)

    pc.decrypted_credentials(provider)  # backend/src/tollms/services/provider_credentials.py:77
    assert len(calls) == 1
    assert len(pc._decrypted_cache) == 1

    pc.invalidate_decrypted_credentials(pid)  # delete path: backend/src/tollms/api/providers/service.py:244-245

    assert pc._decrypted_cache == {}
    pc.decrypted_credentials(provider)  # backend/src/tollms/services/provider_credentials.py:77
    assert len(calls) == 2, "deleted provider must not serve stale cache"
