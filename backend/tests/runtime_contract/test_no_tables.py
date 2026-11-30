"""Runtime owns no tables: no writes, no migrations, no model definitions.

Stage-1 same-process credential resolution deliberately keeps ONE read-only
lookup (``LocalCredentialProvider``: ``db.get`` + close, no add/commit) via
the canonical decrypt path. This test pins that boundary: if runtime ever gains a
write, a migration, or a table definition, it fails.
"""

from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[2] / "apps" / "runtime_app"

WRITE_MARKERS = (
    "db.commit", "db.add", "db.delete", "db.flush",
    "mapped_column", "alembic", "op.create_table", "create_all",
    "Base.metadata",
)
# Read-only lookup pinned to credentials.py; nowhere else may touch the DB.
DB_TOUCH_ALLOWLIST = {"credentials.py"}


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


def test_db_touch_confined_to_credential_seam():
    sources = _sources()
    # Model *class* imports (transient shims, enums) perform no I/O and are
    # fine anywhere; session/connection access is the confined part.
    touching = [name for name, text in sources.items()
                if "SessionLocal" in text or "tollms.db" in text]
    assert set(touching) <= DB_TOUCH_ALLOWLIST, f"DB touch leaked: {touching}"
    seam = sources["credentials.py"]
    assert "db.get(" in seam and "db.close()" in seam  # read-only pincers
