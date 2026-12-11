"""Scheduler drop delegation: the purge path calls the canonical impl (IF-03).

``_drop_qdrant_points`` is a thin wrapper: empty input short-circuits to 0
without touching the engine, an unreachable store drops 0, otherwise it
delegates to ``memory_expiry._drop_grouped`` with the same collection map
and the ``account purge <label>`` label. Boundary mocked, args asserted.
"""

import tollms.services.jobs.scheduler as sched


def _patch(monkeypatch, **kw):
    import tollms.services.memory_expiry as engine

    calls = {}

    def _resolve_store(_arg):
        calls["resolve"] = _arg
        return kw.get("store", "STORE")

    def _drop_grouped(store, by_collection, label):
        calls["drop"] = (store, by_collection, label)
        return kw.get("result", 7)

    monkeypatch.setattr(engine, "_resolve_store", _resolve_store)
    monkeypatch.setattr(engine, "_drop_grouped", _drop_grouped)
    return calls


def test_empty_input_short_circuits_without_engine(monkeypatch):
    import tollms.services.memory_expiry as engine

    called = []
    monkeypatch.setattr(engine, "_resolve_store", lambda _a: called.append(_a))
    assert sched._drop_qdrant_points({}, "kb") == 0
    assert called == []


def test_unreachable_store_drops_zero_without_delegate(monkeypatch):
    import tollms.services.memory_expiry as engine

    dropped = []
    monkeypatch.setattr(engine, "_resolve_store", lambda _a: None)
    monkeypatch.setattr(engine, "_drop_grouped", lambda *a: dropped.append(a))
    assert sched._drop_qdrant_points({"c": ["p1"]}, "kb") == 0
    assert dropped == []


def test_delegates_same_args_to_canonical_impl(monkeypatch):
    by_collection = {"kb-docs": ["p1", "p2"], "mem": ["q9"]}
    calls = _patch(monkeypatch, store="STORE", result=3)
    assert sched._drop_qdrant_points(by_collection, "kb") == 3
    assert calls["resolve"] is None
    assert calls["drop"] == ("STORE", by_collection, "account purge kb")
