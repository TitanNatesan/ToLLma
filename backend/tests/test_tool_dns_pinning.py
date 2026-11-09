"""DNS-rebinding pinning (5.8 follow-up): validated answers pin the socket.

Proves the fetch layer dials only validated IPs even when DNS flips
between validation and fetch, without touching SNI/Host behavior.
"""

import socket

import pytest

from tollms.services.tools import security as sec


def _good_resolve(host: str) -> list[str]:
    return {"good.example": ["93.184.216.1"]}[host]


def test_fetch_dials_pinned_answers_despite_dns_flip() -> None:
    seen: list[str] = []

    def _fetch(url: str):
        infos = socket.getaddrinfo("good.example", None)
        seen.extend(info[4][0] for info in infos)
        return 200, {}, {"output": "ok"}

    real = socket.getaddrinfo
    calls = {"n": 0}

    def _flapping(host, *a, **k):
        calls["n"] += 1
        if calls["n"] > 1:  # DNS flips to internal after validation
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                     ("169.254.169.254", 80))]
        return real(host, *a, **k)

    socket.getaddrinfo = _flapping
    try:
        body, _ = sec.walk_redirects("http://good.example/x", fetch=_fetch,
                                     resolve=_good_resolve)
    finally:
        socket.getaddrinfo = real
    assert body == {"output": "ok"}
    assert seen and all(ip == "93.184.216.1" for ip in seen), seen


def test_redirect_hop_pins_each_host() -> None:
    dns = {"a.example": ["93.184.216.1"], "b.example": ["93.184.216.2"]}
    dialed: list[str] = []

    def _fetch(url: str):
        host = url.split("/")[2]
        dialed.append(socket.getaddrinfo(host, 80)[0][4][0])
        if "a.example" in url:
            return 302, {"location": "http://b.example/y"}, None
        return 200, {}, {"output": "done"}

    body, final = sec.walk_redirects(
        "http://a.example/start", fetch=_fetch,
        resolve=lambda h: dns[h])
    assert body == {"output": "done"} and final.endswith("/y")
    assert dialed == ["93.184.216.1", "93.184.216.2"], dialed


def test_unpinned_hosts_fall_through_to_real_dns() -> None:
    with sec.pinned_dns({"good.example": ["93.184.216.1"]}):
        infos = socket.getaddrinfo("good.example", None)
        assert [i[4][0] for i in infos] == ["93.184.216.1"]
    # outside the scope, real resolution applies (example.com is public)
    assert socket.getaddrinfo("example.com", 80)


def test_pins_restored_after_scope() -> None:
    real = socket.getaddrinfo
    with sec.pinned_dns({"good.example": ["93.184.216.1"]}):
        assert socket.getaddrinfo is not real
    assert socket.getaddrinfo is real


def test_pin_dns_has_no_opt_out_fetch_stays_pinned() -> None:
    """The ``pin_dns`` opt-out is removed: fetches always dial pinned answers."""
    import inspect

    assert "pin_dns" not in inspect.signature(sec.walk_redirects).parameters
    seen: list[str] = []

    def _fetch(url: str):
        infos = socket.getaddrinfo("good.example", None)
        seen.extend(info[4][0] for info in infos)
        return 200, {}, {"output": "ok"}

    body, _ = sec.walk_redirects("http://good.example/x", fetch=_fetch,
                                  resolve=_good_resolve)
    assert body == {"output": "ok"}
    assert seen and all(ip == "93.184.216.1" for ip in seen), seen


def test_pinned_dns_holds_module_lock_during_fetch() -> None:
    """Pin+fetch is atomic: the module lock is held inside the scope body."""
    with sec.pinned_dns({"good.example": ["93.184.216.1"]}):
        assert sec._PIN_LOCK.locked()  # noqa: SLF001
    assert not sec._PIN_LOCK.locked()  # noqa: SLF001


def test_pinned_dns_emits_ipv6_4_tuple_sockaddr() -> None:
    with sec.pinned_dns({"v6.example": ["2001:db8::1"]}):
        infos = socket.getaddrinfo("v6.example", 443)
    assert infos[0][4] == ("2001:db8::1", 443, 0, 0)
