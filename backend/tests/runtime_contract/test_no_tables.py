"""Runtime owns no tables: no writes, no migrations, no model definitions.

Stage-1 boundary (BE-09): the providers-table read and canonical decrypt
live platform-side (``tollms.api.keys.internal.read_provider_material``);
provider-runtime holds only session plumbing. This test pins that boundary:
if runtime ever gains a write, a migration, a table definition, a providers
model import, or a direct row read, it fails.
"""

from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[2] / "apps" / "runtime_app"

WRITE_MARKERS = (
    "db.commit", "db.add", "db.delete", "db.flush",
    "mapped_column", "alembic", "op.create_table", "create_all",
    "Base.metadata",
)


def _sources() -> dict[str, str]:
    return {p.name: p.read_text() for p in APP_DIR.rglob("*.py")}


def test_no_db_writes_or_table_definitions():
    sources = _sources()
    assert sources, "runtime_app has no python sources"
    violations = [
        f"{name}: {marker}" for name, text in sources.items()
        for marker in WRITE_MARKERS if marker in text
    ]
    assert not violations, f"Runtime must not write/define tables: {violations}"


def test_no_migrations_or_models_package():
    assert not list(APP_DIR.glob("**/alembic/**"))
    assert not list(APP_DIR.glob("**/migrations/**"))
    assert not (APP_DIR / "models").exists()


def test_no_provider_table_touch_runtime_side():
    """BE-09 invariant: no providers-model import and no direct row read.

    The row read + canonical decrypt live platform-side; runtime holds only
    session plumbing. ``SessionLocal`` plumbing (lazy default factory +
    ``db.close()`` in ``credentials.py``) is exempted until CUTOVER removes
    the same-process fallbacks entirely.
    """
    sources = _sources()
    model_imports = [name for name, text in sources.items()
                     if "tollms.models.provider" in text]
    # Adjudicated residuals (reviewer BE-09 APPROVED, Info 2; P1-02 Phase 1):
    # wiring.py's import is transient-only (in-memory adapter shim, zero I/O);
    # factory.py's import is routing-only (Provider/ProviderType annotations +
    # ProviderType-keyed routing dict, zero I/O -- verified: no db.get,
    # SessionLocal, decrypted_credentials, or mapped_column in the file).
    # Both exemptions die at CUTOVER with the same-process fallbacks.
    # Pinned, not blessed blindly: each exempted file must stay free of any
    # table touch (row read, canonical decrypt, session creation).
    assert set(model_imports) <= {"wiring.py", "factory.py"}, (
        f"provider model import runtime-side: {model_imports}"
    )
    for shim_name in ("wiring.py", "factory.py"):
        if shim_name in model_imports:
            shim = sources[shim_name]
            assert "db.get(" not in shim, f"{shim_name} performs a row read"
            assert "decrypted_credentials(" not in shim, (
                f"{shim_name} touches the canonical decrypt path"
            )
            assert "SessionLocal" not in shim, (
                f"{shim_name} creates a session (must die at CUTOVER)"
            )
    direct_gets = [name for name, text in sources.items() if "db.get(" in text]
    assert not direct_gets, f"direct db.get runtime-side: {direct_gets}"


def test_credential_seam_has_no_platform_imports():
    """WEAK-2 (cutover): the seam is HTTP-only -- no row read, no decrypt.

    BE-09: the providers row model and the canonical decrypt live
    platform-side behind POST /internal/v1/credential/{redeem,resolve}.
    ``credentials.py`` must import neither ``Provider``
    (tollms.models.provider) nor ``decrypted_credentials`` nor
    ``read_provider_material`` itself. HTTP markers (PLATFORM_BASE_URL,
    httpx, ``_resolve_via_http``) must be present.
    """
    seam = (APP_DIR / "credentials.py").read_text()
    assert "tollms.models.provider" not in seam
    assert "decrypted_credentials" not in seam
    assert "read_provider_material" not in seam
    assert "PLATFORM_BASE_URL" in seam
    assert "_resolve_via_http" in seam
