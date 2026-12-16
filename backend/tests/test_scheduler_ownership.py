"""A-04/A-05 scheduler + visibility hardening ownership tests.

No DB, no app boot (no TestClient, no scheduler start): pure shape/policy
assertions over ``JOB_DEFS``, the repo-sync lock choice, and the startup
visibility loggers.
"""

import inspect
import logging

import apps.platform_app.main as app_main
from tollms.services.cache import keys as cache_keys
from tollms.services.clients import platform as platform_client
from tollms.services.clients import workspace as workspace_client
from tollms.services.jobs import scheduler as jobs_scheduler
from tollms.services.model_repository import scheduler as repo_scheduler

_EXPECTED_OPS_JOB_IDS = frozenset(
    {
        "budget-holds",
        "provider-health",
        "usage-rollup",
        "ops-cleanup",
        "account-deletion",
        "promptlog-cleanup",
        "memory-sweep",
        "retention-purge",
        "approval-expiry",
    }
)

# Interval kwarg -> expected misfire grace (well under the interval).
_EXPECTED_MISFIRE = {
    ("minutes", 5): 120,
    ("hours", 1): 600,
    ("hours", 24): 3600,
    ("days", 1): 3600,
}

# Canonical seam env names (+ the shared alias the Settings gate also honors).
_SEAM_ENV_VARS = (
    "PROVIDER_RUNTIME_BASE_URL",
    "PLATFORM_BASE_URL",
    "PLATFORM_WORKSPACE_BASE_URL",
    "WORKSPACE_BASE_URL",
)


def test_job_defs_all_have_explicit_dedup_policy():
    """Every ops job sets coalesce/max_instances/misfire_grace_time explicitly."""
    assert jobs_scheduler.JOB_DEFS, "JOB_DEFS must not be empty"
    for job in jobs_scheduler.JOB_DEFS:
        assert job["coalesce"] is True, f"{job.get('id')}: coalesce must be True"
        assert job["max_instances"] == 1, f"{job.get('id')}: max_instances must be 1"
        grace = job.get("misfire_grace_time")
        assert isinstance(grace, int) and grace > 0, (
            f"{job.get('id')}: misfire_grace_time must be a positive int"
        )
        assert job.get("id") and callable(job.get("func")), (
            f"{job.get('id')}: id/func must be present"
        )
        assert job.get("trigger") == "interval", (
            f"{job.get('id')}: trigger must be interval"
        )


def test_job_defs_expected_ids():
    """The 9 ops jobs named by the startup ownership line are all registered.
    (Phase 4/5: eval-worker scheduler job removed — eval runs belong to the
    durable platform worker; approval-expiry sweep replaced it.)"""
    assert {j["id"] for j in jobs_scheduler.JOB_DEFS} == _EXPECTED_OPS_JOB_IDS


def test_job_defs_misfire_grace_scales_with_interval():
    """Grace stays well under the interval (5m->120s, 1h->600s, 24h/1d->3600s)."""
    for job in jobs_scheduler.JOB_DEFS:
        interval = next(
            (k, job[k]) for k in ("minutes", "hours", "days") if k in job
        )
        assert job["misfire_grace_time"] == _EXPECTED_MISFIRE[interval], (
            f"{job['id']}: misfire {job['misfire_grace_time']} != "
            f"expected {_EXPECTED_MISFIRE[interval]} for {interval}"
        )


def test_repo_sync_uses_dedicated_lock_not_shared_ops_lock():
    """Repo-sync guards on LOCK_REPO_SYNC, never the shared ops LOCK_SCHEDULER."""
    assert cache_keys.LOCK_REPO_SYNC != cache_keys.LOCK_SCHEDULER
    source = inspect.getsource(repo_scheduler._sync_job)
    assert "locked_sync(cache_keys.LOCK_REPO_SYNC" in source
    assert "locked_sync(cache_keys.LOCK_SCHEDULER" not in source


def test_repo_sync_add_job_has_explicit_dedup_policy():
    """The 6h catalog-sync add_job sets misfire/coalesce/max_instances explicitly."""
    source = inspect.getsource(repo_scheduler.start)
    for kwarg in ("misfire_grace_time", "coalesce", "max_instances"):
        assert kwarg in source, f"repo start() must pass {kwarg} explicitly"


def test_visibility_loggers_exist_and_callable(caplog):
    """Startup ownership line names both schedulers + the replica policy."""
    assert callable(app_main.log_scheduler_ownership)
    assert callable(app_main.log_seam_visibility)
    with caplog.at_level(logging.INFO, logger="apps.platform_app.main"):
        app_main.log_scheduler_ownership()
    text = caplog.text
    assert "model-repository-sync" in text
    assert "operations" in text
    assert "single active replica" in text


def test_seam_visibility_logs_effective_mode_per_service(caplog, monkeypatch):
    """Seam line resolves same-process vs http-cut per service (all unset)."""
    for var in _SEAM_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    with caplog.at_level(logging.INFO, logger="apps.platform_app.main"):
        app_main.log_seam_visibility()
    text = caplog.text
    assert "seam" in text.lower()
    assert "same-process" in text


def test_seam_visibility_warns_on_cutover_only_urls(caplog, monkeypatch):
    """Set-but-ignored CUTOVER-only base URLs produce explicit warnings."""
    for var in _SEAM_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("PLATFORM_BASE_URL", "http://platform:8000")
    monkeypatch.setenv("WORKSPACE_BASE_URL", "http://workspace:8000")
    with caplog.at_level(logging.INFO, logger="apps.platform_app.main"):
        app_main.log_seam_visibility()
    warnings = [r.message for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("check_pools" in w and "CUTOVER" in w for w in warnings), (
        "must warn that check_pools is CUTOVER-only"
    )
    assert any("enqueue_promptlog" in w and "CUTOVER" in w for w in warnings), (
        "must warn that enqueue_promptlog is CUTOVER-only"
    )


def test_cutover_only_paths_documented():
    """check_pools/enqueue_promptlog exist and declare CUTOVER-only semantics."""
    assert callable(platform_client.check_pools)
    assert callable(workspace_client.enqueue_promptlog)
    assert "CUTOVER" in (platform_client.check_pools.__doc__ or "")
    assert "CUTOVER" in (workspace_client.enqueue_promptlog.__doc__ or "")
    seam_source = inspect.getsource(app_main.log_seam_visibility)
    assert "check_pools" in seam_source
    assert "enqueue_promptlog" in seam_source
