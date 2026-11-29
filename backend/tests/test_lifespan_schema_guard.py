"""Lifespan schema-readiness guards (fresh-boot hardening).

The S1 gateway lifespan runs ``sweep_stale_running`` and the model-catalog
``_sync_job`` at startup, before migrations may have run. Both probe for
their table first and skip with a single INFO "schema not ready" line when
the table is absent -- never raising, never a traceback. An inconclusive
probe (no bind, connection down, ...) falls through to the normal path so
genuine errors still surface exactly as before.

Pure-unit pins: the inspector and the query/sync layers are mocked, so no
live DB is required for these tests.
"""

import logging
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from tollms.models.message import Message, MessageStatus
from tollms.models.model_repository import SyncRun
from tollms.services import generation as generation_engine
from tollms.services.model_repository import scheduler as sched


def _stub_inspector(monkeypatch, module, *, has_table: bool) -> MagicMock:
    inspector = MagicMock()
    inspector.has_table.return_value = has_table
    monkeypatch.setattr(module, "sa_inspect", lambda bind: inspector)
    return inspector


def _schema_not_ready_records(caplog) -> list:
    return [r for r in caplog.records if "schema not ready" in r.getMessage()]


def _assert_single_clean_info(records) -> None:
    """Exactly one INFO line, no traceback attached."""
    assert len(records) == 1
    rec = records[0]
    assert rec.levelno == logging.INFO
    assert not rec.exc_info and not rec.exc_text


def _fake_db(bind) -> MagicMock:
    db = MagicMock()
    if isinstance(bind, Exception):
        db.get_bind.side_effect = bind
    else:
        db.get_bind.return_value = bind
    return db


# --- generation.sweep_stale_running ---


def test_sweep_returns_zero_when_schema_missing(monkeypatch, caplog) -> None:
    db = _fake_db(object())
    inspector = _stub_inspector(monkeypatch, generation_engine, has_table=False)
    caplog.set_level(logging.INFO)
    assert generation_engine.sweep_stale_running(db, reason="boot") == 0
    inspector.has_table.assert_called_once_with(Message.__tablename__)
    _assert_single_clean_info(_schema_not_ready_records(caplog))
    db.scalars.assert_not_called()
    db.commit.assert_not_called()
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_sweep_runs_normal_path_when_schema_present(monkeypatch, caplog) -> None:
    rows = [
        SimpleNamespace(status=MessageStatus.RUNNING, completed_at=None, error=None),
        SimpleNamespace(status=MessageStatus.QUEUED, completed_at=None, error="kept"),
    ]
    db = _fake_db(object())
    db.scalars.return_value = list(rows)
    _stub_inspector(monkeypatch, generation_engine, has_table=True)
    caplog.set_level(logging.INFO)
    assert generation_engine.sweep_stale_running(db, reason="boot") == 2
    for row in rows:
        assert row.status == MessageStatus.FAILED
        assert row.completed_at is not None
    assert rows[0].error == "boot"
    assert rows[1].error == "kept"
    db.commit.assert_called_once_with()
    assert _schema_not_ready_records(caplog) == []


@pytest.mark.parametrize("bind", [None, RuntimeError("down")], ids=["no-bind", "probe-error"])
def test_sweep_probe_failure_falls_through_to_normal_path(monkeypatch, caplog, bind) -> None:
    db = _fake_db(bind)
    db.scalars.return_value = []
    _stub_inspector(monkeypatch, generation_engine, has_table=True)
    caplog.set_level(logging.INFO)
    assert generation_engine.sweep_stale_running(db, reason="boot") == 0
    db.scalars.assert_called_once()
    assert _schema_not_ready_records(caplog) == []


# --- model_repository.scheduler._sync_job ---


@contextmanager
def _acquired():
    yield True


def _patch_sync_job(monkeypatch, *, bind, has_table: bool):
    db = _fake_db(bind)
    inspector = _stub_inspector(monkeypatch, sched, has_table=has_table)
    monkeypatch.setattr(sched, "locked_sync", lambda *a, **k: _acquired())
    monkeypatch.setattr(sched, "SessionLocal", lambda: db)
    run_mock = MagicMock(return_value=SimpleNamespace(status="done"))
    monkeypatch.setattr(sched, "run_sync", run_mock)
    return db, run_mock, inspector


def test_sync_job_skips_when_schema_missing(monkeypatch, caplog) -> None:
    db, run_mock, inspector = _patch_sync_job(monkeypatch, bind=object(), has_table=False)
    caplog.set_level(logging.INFO)
    assert sched._sync_job() is None
    inspector.has_table.assert_called_once_with(SyncRun.__tablename__)
    run_mock.assert_not_called()
    _assert_single_clean_info(_schema_not_ready_records(caplog))
    db.close.assert_called_once_with()
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_sync_job_runs_normal_path_when_schema_present(monkeypatch, caplog) -> None:
    db, run_mock, _ = _patch_sync_job(monkeypatch, bind=object(), has_table=True)
    caplog.set_level(logging.INFO)
    assert sched._sync_job() is None
    run_mock.assert_called_once_with(db)
    assert _schema_not_ready_records(caplog) == []
    assert any("finished" in r.getMessage() for r in caplog.records)
    db.close.assert_called_once_with()


@pytest.mark.parametrize("bind", [None, RuntimeError("down")], ids=["no-bind", "probe-error"])
def test_sync_job_probe_failure_falls_through_to_normal_path(monkeypatch, caplog, bind) -> None:
    db, run_mock, _ = _patch_sync_job(monkeypatch, bind=bind, has_table=True)
    caplog.set_level(logging.INFO)
    assert sched._sync_job() is None
    run_mock.assert_called_once_with(db)
    assert _schema_not_ready_records(caplog) == []
    db.close.assert_called_once_with()
