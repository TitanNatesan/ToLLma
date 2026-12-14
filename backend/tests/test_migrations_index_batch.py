"""DB-02/DB-11 index-batch validator: 15 plain btree FK indexes.

Baseline (read-only; never edited by this suite):
- backend/alembic/versions/db02_db11_missing_fk_indexes.py:42-58
  (_INDEXES, parent db05_budget_hold_request_id, no data/FK/nullability changes)
- Models carry the same 15 Index() definitions (agents/tools/prompts/kb/
  embedding_mappings/memory); create_all on the isolated TEST DB materialises
  them, so pg_indexes presence proves model parity.
- Shared DB NOT upgraded (stays at sec04-applied state + unapplied chain);
  this suite touches the isolated TEST DB (conftest `db` fixture) + read-only
  alembic script inspection only. Graphify stale; grep only.
"""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.orm import Session

EXPECTED_INDEXES: tuple[str, ...] = (
    "ix_mcp_servers_secret_id",
    "ix_tools_mcp_server_id",
    "ix_tool_credentials_secret_id",
    "ix_agents_active_version_id",
    "ix_agent_runs_agent_id",
    "ix_agent_runs_initiated_by_user_id",
    "ix_agent_runs_cancelled_by",
    "ix_agent_approvals_step_id",
    "ix_agent_approvals_decided_by",
    "ix_prompt_versions_agent_version_id",
    "ix_prompt_versions_created_by",
    "ix_knowledge_bases_dual_write_model_id",
    "ix_kb_embedding_migrations_from_model_id",
    "ix_kb_embedding_migrations_to_model_id",
    "ix_memory_facts_supersedes_id",
)


def test_all_15_indexes_exist_on_test_db(db: Session) -> None:
    missing = [
        name
        for name in EXPECTED_INDEXES
        if db.execute(
            text("SELECT 1 FROM pg_indexes WHERE indexname = :name"),
            {"name": name},
        ).first()
        is None
    ]
    assert not missing, f"missing FK indexes on TEST DB: {missing}"


def test_all_15_indexes_are_plain_nonunique_btree(db: Session) -> None:
    bad: list[str] = []
    for name in EXPECTED_INDEXES:
        row = db.execute(
            text(
                "SELECT i.indisunique, c.relkind, pg_get_indexdef(c.oid) AS def "
                "FROM pg_class c JOIN pg_index i ON i.indexrelid = c.oid "
                "WHERE c.relname = :name"
            ),
            {"name": name},
        ).first()
        if row is None or row[0] is not False or "USING btree" not in str(row[2]):
            bad.append(name)
    assert not bad, f"non-plain-btree indexes (expected plain btree, non-unique): {bad}"


def test_head_chain_single_head_parent_db05() -> None:
    backend_dir = Path(__file__).resolve().parent.parent
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    assert tuple(script.get_heads()) == ("sec05_kek_status_index",)
    rev = script.get_revision("sec05_kek_status_index")
    assert rev is not None and rev.down_revision == "db12_index_debt_close"
    rev = script.get_revision("db12_index_debt_close")
    assert rev is not None and rev.down_revision == "db02_db11_missing_fk_indexes"
    rev = script.get_revision("db02_db11_missing_fk_indexes")
    assert rev is not None and rev.down_revision == "db05_budget_hold_request_id"
