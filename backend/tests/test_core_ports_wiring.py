"""PY-04 core-port wiring: api lifespan injects services impls into core.

After configure_core_ports():
* tollms.core.rate_limit provider resolves: await provider() -> Redis|None,
  no TypeError (bound-method provider, same object lifespan injects).
* tollms.core.sessions store satisfies the SessionStore protocol
  (get/set/delete/sadd/smembers/mget/srem/expire).

Unwired core fails CLOSED (503 writes / silent reads), same as Valkey-down;
key wire formats unchanged (tollma: prefixes). No Valkey writes here (client
resolve may PING only); globals reset in finally so no leak to other tests.

Limitation (stale-graphify note): index treated as stale; built from
lifespan.configure_core_ports + core port shapes only, no graph results.
"""

import asyncio

from redis.asyncio import Redis


def test_configure_core_ports_wires_rate_limit_and_sessions() -> None:
    from tollms.api.lifespan import configure_core_ports
    from tollms.core import rate_limit as rl
    from tollms.core import sessions as sess

    configure_core_ports()
    try:
        provider = rl._client_provider  # noqa: SLF001 -- wiring assertion needs the port itself
        assert callable(provider), "rate_limit provider not injected"
        resolved = asyncio.run(provider())
        assert resolved is None or isinstance(resolved, Redis), type(resolved)

        store = sess._store  # noqa: SLF001 -- wiring assertion needs the port itself
        assert store is not None, "session store not injected"
        for method in ("get", "set", "delete", "sadd",
                       "smembers", "mget", "srem", "expire"):
            assert callable(getattr(store, method, None)), \
                f"session store missing SessionStore.{method}"
    finally:
        rl.reset_rate_limit_client()
        sess.reset_session_store()
        sess.configure_session_emitter(None)
    print("\nVERIFIED core-ports: rate_limit provider resolves Redis-or-None, "
          "session store satisfies SessionStore protocol")
