"""Single-gate auth mapping: finish_key_context order + lazy IP (BE-06).

Unit-level (no HTTP, no DB): KeyContext-shaped namespaces through the
canonical tail. Pins the fail-closed order — missing/invalid -> 401,
owner/disabled/expired -> 403, expiry checked BEFORE the IP gate — and the
lazy-IP contract: a 401 never resolves (or pays for) the client IP.
"""

from types import SimpleNamespace

import pytest

from tollms.core.exceptions import (
    AccountPendingDeletionError,
    AuthenticationError,
    ForbiddenError,
)
from tollms.services.gateway import auth as gate_auth


def _ctx(**overrides):
    base = {
        "key_prefix": "tma_sk_test",
        "owner_is_deleted": False,
        "owner_is_active": True,
        "owner_pending_deletion": False,
        "enabled": True,
        "allow_rules": (),
        "deny_rules": (),
        "is_expired": lambda: False,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _resolve_ip(calls, value="9.9.9.9"):
    def _resolve():
        calls.append(1)
        return value

    return _resolve


def test_missing_and_unknown_key_401_without_touching_ip():
    calls: list = []
    with pytest.raises(AuthenticationError):
        gate_auth.finish_key_context(None, None, _resolve_ip(calls))
    with pytest.raises(AuthenticationError):
        gate_auth.finish_key_context(None, "tma_sk_nope", _resolve_ip(calls))
    assert calls == []


def test_owner_gates_403_in_order():
    calls: list = []
    with pytest.raises(ForbiddenError, match="disabled"):
        gate_auth.finish_key_context(
            _ctx(owner_is_deleted=True), "tma_sk_x", _resolve_ip(calls)
        )
    with pytest.raises(ForbiddenError, match="disabled"):
        gate_auth.finish_key_context(
            _ctx(owner_is_active=False), "tma_sk_x", _resolve_ip(calls)
        )
    assert calls == []


def test_pending_deletion_403():
    calls: list = []
    with pytest.raises(AccountPendingDeletionError):
        gate_auth.finish_key_context(
            _ctx(owner_pending_deletion=True), "tma_sk_x", _resolve_ip(calls)
        )
    assert calls == []


def test_disabled_and_expired_key_403():
    calls: list = []
    with pytest.raises(ForbiddenError, match="disabled"):
        gate_auth.finish_key_context(_ctx(enabled=False), "tma_sk_x", _resolve_ip(calls))
    assert calls == []


def test_expiry_checked_before_ip_gate_and_never_resolves_ip_on_deny():
    calls: list = []

    def _boom():
        calls.append(1)
        raise AssertionError("IP must not resolve once the key is expired")

    with pytest.raises(ForbiddenError, match="expired"):
        gate_auth.finish_key_context(
            _ctx(is_expired=lambda: True), "tma_sk_x", _boom
        )
    assert calls == []


def test_valid_key_returns_ctx_and_resolves_ip_once():
    calls: list = []
    ctx = _ctx()
    assert gate_auth.finish_key_context(ctx, "tma_sk_x", _resolve_ip(calls)) is ctx
    assert calls == [1]


def test_ip_denied_key_403_after_single_resolve():
    calls: list = []
    ctx = _ctx(deny_rules=("9.9.9.9/32",))
    with pytest.raises(ForbiddenError, match="IP"):
        gate_auth.finish_key_context(ctx, "tma_sk_x", _resolve_ip(calls))
    assert calls == [1]
