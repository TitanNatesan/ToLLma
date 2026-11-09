"""Phase 5 agents/tools/secrets models (5.1+5.4).

Revision ID: agents_p5
Revises: kb_phase4

New tables (all new, no backfill), created in dependency order:
- secrets, secret_versions (immutable), secret_access_events (append-only).
- mcp_servers, tools (+mcp_server_id kind CHECK), tool_credentials,
  tool_invocations (args_hash only).
- agents (+active_version_id pointer, added after agent_versions exists —
  circular FK, same P3 pattern as prompt_templates.current_version_id),
  agent_versions (immutable snapshots), agent_tool/kb/guardrail_bindings,
  agent_runs (+explicit attribution), agent_steps, agent_approvals,
  agent_grants.

Tightens two P3 bare-UUID columns into real FKs (their docstring promised
this once the agents tables landed):
- prompt_versions.agent_version_id -> agent_versions.id SET NULL
- prompt_associations.agent_version_id -> agent_versions.id CASCADE

Downgrade drops the FKs then the sixteen tables.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'agents_p5'
down_revision: str | None = 'kb_phase4'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "secrets",
        sa.Column("owner_user_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("owner_org_id", sa.UUID(), sa.ForeignKey("organizations.id"), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("current_version_no", sa.Integer(), server_default="1", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rotated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by", sa.UUID(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("(owner_user_id IS NULL) <> (owner_org_id IS NULL)", name="ck_secrets_owner_xor"),
        sa.CheckConstraint("kind IN ('provider', 'tool', 'mcp', 'integration')", name="ck_secrets_kind"),
    )
    op.create_index("uq_secrets_user_name", "secrets", ["owner_user_id", "name"],
                    unique=True, postgresql_where=sa.text("owner_user_id IS NOT NULL AND is_deleted = false"))
    op.create_index("uq_secrets_org_name", "secrets", ["owner_org_id", "name"],
                    unique=True, postgresql_where=sa.text("owner_org_id IS NOT NULL AND is_deleted = false"))
    op.create_index("ix_secrets_user", "secrets", ["owner_user_id"])
    op.create_index("ix_secrets_org", "secrets", ["owner_org_id"])
    op.create_index("ix_secrets_created", "secrets", ["created_at"])

    op.create_table(
        "secret_versions",
        sa.Column("secret_id", sa.UUID(), sa.ForeignKey("secrets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("encrypted_blob", sa.Text(), nullable=False),
        sa.Column("created_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("secret_id", "version_no", name="uq_secret_versions_no"),
    )
    op.create_index("ix_secret_versions_secret", "secret_versions", ["secret_id"])

    op.create_table(
        "secret_access_events",
        sa.Column("secret_id", sa.UUID(), sa.ForeignKey("secrets.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("actor_user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("purpose", postgresql.JSONB(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_secret_access_events_secret_created", "secret_access_events",
                    ["secret_id", "created_at"])

    op.create_table(
        "mcp_servers",
        sa.Column("owner_user_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("owner_org_id", sa.UUID(), sa.ForeignKey("organizations.id"), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("base_url", sa.Text(), nullable=False),
        sa.Column("transport", sa.Text(), nullable=False),
        sa.Column("secret_id", sa.UUID(), sa.ForeignKey("secrets.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("timeout_s", sa.Integer(), server_default="30", nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by", sa.UUID(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("(owner_user_id IS NULL) <> (owner_org_id IS NULL)", name="ck_mcp_servers_owner_xor"),
        sa.CheckConstraint("transport IN ('sse', 'streamable-http')", name="ck_mcp_servers_transport"),
        sa.CheckConstraint("timeout_s > 0", name="ck_mcp_servers_timeout"),
    )
    op.create_index("uq_mcp_servers_user_name", "mcp_servers", ["owner_user_id", "name"],
                    unique=True, postgresql_where=sa.text("owner_user_id IS NOT NULL AND is_deleted = false"))
    op.create_index("uq_mcp_servers_org_name", "mcp_servers", ["owner_org_id", "name"],
                    unique=True, postgresql_where=sa.text("owner_org_id IS NOT NULL AND is_deleted = false"))
    op.create_index("ix_mcp_servers_user", "mcp_servers", ["owner_user_id"])
    op.create_index("ix_mcp_servers_org", "mcp_servers", ["owner_org_id"])

    op.create_table(
        "tools",
        sa.Column("owner_user_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("owner_org_id", sa.UUID(), sa.ForeignKey("organizations.id"), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("mcp_server_id", sa.UUID(), sa.ForeignKey("mcp_servers.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("schema_", postgresql.JSONB(), nullable=False),
        sa.Column("timeout_s", sa.Integer(), server_default="30", nullable=False),
        sa.Column("max_concurrency", sa.Integer(), server_default="5", nullable=False),
        sa.Column("risk", sa.Text(), server_default="low", nullable=False),
        sa.Column("approval_required", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by", sa.UUID(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("(owner_user_id IS NULL) <> (owner_org_id IS NULL)", name="ck_tools_owner_xor"),
        sa.CheckConstraint("kind IN ('http', 'mcp')", name="ck_tools_kind"),
        sa.CheckConstraint("((kind = 'mcp') AND (mcp_server_id IS NOT NULL)) OR ((kind = 'http') AND (mcp_server_id IS NULL))",
                           name="ck_tools_kind_server"),
        sa.CheckConstraint("timeout_s > 0", name="ck_tools_timeout"),
        sa.CheckConstraint("max_concurrency > 0", name="ck_tools_concurrency"),
        sa.CheckConstraint("risk IN ('low', 'high')", name="ck_tools_risk"),
    )
    op.create_index("uq_tools_user_name", "tools", ["owner_user_id", "name"],
                    unique=True, postgresql_where=sa.text("owner_user_id IS NOT NULL AND is_deleted = false"))
    op.create_index("uq_tools_org_name", "tools", ["owner_org_id", "name"],
                    unique=True, postgresql_where=sa.text("owner_org_id IS NOT NULL AND is_deleted = false"))
    op.create_index("ix_tools_user", "tools", ["owner_user_id"])
    op.create_index("ix_tools_org", "tools", ["owner_org_id"])
    op.create_index("ix_tools_kind", "tools", ["kind"])

    op.create_table(
        "tool_credentials",
        sa.Column("tool_id", sa.UUID(), sa.ForeignKey("tools.id", ondelete="CASCADE"), nullable=False),
        sa.Column("secret_id", sa.UUID(), sa.ForeignKey("secrets.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tool_id", name="uq_tool_credentials_tool"),
    )

    op.create_table(
        "tool_invocations",
        sa.Column("tool_id", sa.UUID(), sa.ForeignKey("tools.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("invoked_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("args_hash", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("status IN ('succeeded', 'failed')", name="ck_tool_invocations_status"),
    )
    op.create_index("ix_tool_invocations_tool_created", "tool_invocations", ["tool_id", "created_at"])
    op.create_index("ix_tool_invocations_user_created", "tool_invocations", ["invoked_by", "created_at"])

    op.create_table(
        "agents",
        sa.Column("owner_user_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("owner_org_id", sa.UUID(), sa.ForeignKey("organizations.id"), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        # active_version_id added AFTER agent_versions exists (circular FK).
        sa.Column("visibility", sa.Text(), server_default="private", nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by", sa.UUID(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("(owner_user_id IS NULL) <> (owner_org_id IS NULL)", name="ck_agents_owner_xor"),
        sa.CheckConstraint("visibility IN ('private', 'org')", name="ck_agents_visibility"),
    )
    op.create_index("uq_agents_user_name", "agents", ["owner_user_id", "name"],
                    unique=True, postgresql_where=sa.text("owner_user_id IS NOT NULL AND is_deleted = false"))
    op.create_index("uq_agents_org_name", "agents", ["owner_org_id", "name"],
                    unique=True, postgresql_where=sa.text("owner_org_id IS NOT NULL AND is_deleted = false"))
    op.create_index("ix_agents_user", "agents", ["owner_user_id"])
    op.create_index("ix_agents_org", "agents", ["owner_org_id"])
    op.create_index("ix_agents_created", "agents", ["created_at"])

    op.create_table(
        "agent_versions",
        sa.Column("agent_id", sa.UUID(), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("instructions", sa.Text(), nullable=False),
        sa.Column("model_config", postgresql.JSONB(), nullable=False),
        sa.Column("memory_config", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("execution_limits", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.Text(), server_default="draft", nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("agent_id", "version_no", name="uq_agent_versions_no"),
        sa.CheckConstraint("status IN ('draft', 'published', 'archived')", name="ck_agent_versions_status"),
    )
    op.create_index("uq_agent_versions_open_draft", "agent_versions", ["agent_id"],
                    unique=True, postgresql_where=sa.text("status = 'draft'"))
    op.create_index("ix_agent_versions_agent_status", "agent_versions", ["agent_id", "status"])
    op.add_column("agents",
                  sa.Column("active_version_id", sa.UUID(), nullable=True))
    op.create_foreign_key("fk_agents_active_version", "agents",
                          "agent_versions", ["active_version_id"], ["id"],
                          ondelete="SET NULL")

    op.create_table(
        "agent_tool_bindings",
        sa.Column("agent_version_id", sa.UUID(), sa.ForeignKey("agent_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("tool_id", sa.UUID(), sa.ForeignKey("tools.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("config", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("agent_version_id", "tool_id", name="uq_agent_tool_bindings"),
    )
    op.create_index("ix_agent_tool_bindings_tool", "agent_tool_bindings", ["tool_id"])

    op.create_table(
        "agent_kb_bindings",
        sa.Column("agent_version_id", sa.UUID(), sa.ForeignKey("agent_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kb_id", sa.UUID(), sa.ForeignKey("knowledge_bases.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("retrieval_override", postgresql.JSONB(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("agent_version_id", "kb_id", name="uq_agent_kb_bindings"),
    )
    op.create_index("ix_agent_kb_bindings_kb", "agent_kb_bindings", ["kb_id"])

    op.create_table(
        "agent_guardrail_bindings",
        sa.Column("agent_version_id", sa.UUID(), sa.ForeignKey("agent_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("policy_id", sa.UUID(), sa.ForeignKey("guardrail_policies.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("agent_version_id", "policy_id", name="uq_agent_guardrail_bindings"),
    )
    op.create_index("ix_agent_guardrail_bindings_policy", "agent_guardrail_bindings", ["policy_id"])

    op.create_table(
        "agent_runs",
        sa.Column("agent_version_id", sa.UUID(), sa.ForeignKey("agent_versions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("agent_id", sa.UUID(), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("owner_org_id", sa.UUID(), sa.ForeignKey("organizations.id"), nullable=True),
        sa.Column("initiated_by_user_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("api_key_id", sa.UUID(), sa.ForeignKey("api_keys.id", ondelete="SET NULL"), nullable=True),
        sa.Column("conversation_id", sa.UUID(), sa.ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True),
        sa.Column("trace_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="queued", nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("total_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("total_cost_usd", sa.Numeric(12, 6), server_default="0", nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("cancelled_by", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="uq_agent_runs_key"),
        sa.CheckConstraint("(owner_user_id IS NULL) <> (owner_org_id IS NULL)", name="ck_agent_runs_owner_xor"),
        sa.CheckConstraint("status IN ('queued', 'running', 'awaiting_approval', 'cancelled', 'succeeded', 'failed')",
                           name="ck_agent_runs_status"),
    )
    op.create_index("ix_agent_runs_version_created", "agent_runs", ["agent_version_id", "created_at"])
    op.create_index("ix_agent_runs_conversation", "agent_runs", ["conversation_id"])
    op.create_index("ix_agent_runs_status_created", "agent_runs", ["status", "created_at"])
    op.create_index("ix_agent_runs_org_created", "agent_runs", ["owner_org_id", "created_at"])
    op.create_index("ix_agent_runs_user_created", "agent_runs", ["owner_user_id", "created_at"])
    op.create_index("ix_agent_runs_key_created", "agent_runs", ["api_key_id", "created_at"])

    op.create_table(
        "agent_steps",
        sa.Column("run_id", sa.UUID(), sa.ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("prompt_log_id", sa.UUID(), sa.ForeignKey("prompt_logs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("trace_id", sa.Text(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("tokens", postgresql.JSONB(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "seq", name="uq_agent_steps_seq"),
        sa.CheckConstraint("kind IN ('llm', 'tool', 'retrieval', 'memory', 'approval')", name="ck_agent_steps_kind"),
        sa.CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed', 'skipped')", name="ck_agent_steps_status"),
    )
    op.create_index("ix_agent_steps_log", "agent_steps", ["prompt_log_id"])

    op.create_table(
        "agent_approvals",
        sa.Column("run_id", sa.UUID(), sa.ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("step_id", sa.UUID(), sa.ForeignKey("agent_steps.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.Text(), server_default="pending", nullable=False),
        sa.Column("requested_by", sa.UUID(), nullable=False),
        sa.Column("decided_by", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("status IN ('pending', 'approved', 'rejected', 'expired')", name="ck_agent_approvals_status"),
    )
    op.create_index("ix_agent_approvals_run_status", "agent_approvals", ["run_id", "status"])
    op.create_index("ix_agent_approvals_expiry", "agent_approvals", ["status", "expires_at"])

    op.create_table(
        "agent_grants",
        sa.Column("agent_id", sa.UUID(), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("grantee_user_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("grantee_team_id", sa.UUID(), sa.ForeignKey("teams.id"), nullable=True),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("(grantee_user_id IS NULL) <> (grantee_team_id IS NULL)", name="ck_agent_grants_grantee_xor"),
        sa.CheckConstraint("role IN ('viewer', 'editor', 'runner')", name="ck_agent_grants_role"),
    )
    op.create_index("uq_agent_grants_user", "agent_grants", ["agent_id", "grantee_user_id"],
                    unique=True, postgresql_where=sa.text("grantee_user_id IS NOT NULL"))
    op.create_index("uq_agent_grants_team", "agent_grants", ["agent_id", "grantee_team_id"],
                    unique=True, postgresql_where=sa.text("grantee_team_id IS NOT NULL"))

    # FK guard: P3 mapping tables used bare UUIDs (no agents tables yet), so
    # live rows may dangle. No DELETE cleanup here by design: a blind
    # ``NOT IN (SELECT ...)`` wipes the table when the subquery is empty, and
    # silent data loss is worse than a loud failure. If orphans exist the FK
    # creates below fail and the operator resolves them explicitly.
    op.create_foreign_key("fk_prompt_versions_agent_version", "prompt_versions",
                          "agent_versions", ["agent_version_id"], ["id"],
                          ondelete="SET NULL")
    op.create_foreign_key("fk_prompt_associations_agent_version", "prompt_associations",
                          "agent_versions", ["agent_version_id"], ["id"],
                          ondelete="CASCADE")


def downgrade() -> None:
    op.drop_constraint("fk_prompt_associations_agent_version",
                       "prompt_associations", type_="foreignkey")
    op.drop_constraint("fk_prompt_versions_agent_version",
                       "prompt_versions", type_="foreignkey")
    op.drop_constraint("fk_agents_active_version", "agents",
                       type_="foreignkey")
    for table, indexes in (
        ("agent_grants", ("uq_agent_grants_user", "uq_agent_grants_team")),
        ("agent_approvals", ("ix_agent_approvals_run_status",
                             "ix_agent_approvals_expiry")),
        ("agent_steps", ("ix_agent_steps_log",)),
        ("agent_runs", ("ix_agent_runs_version_created",
                        "ix_agent_runs_conversation",
                        "ix_agent_runs_status_created",
                        "ix_agent_runs_org_created",
                        "ix_agent_runs_user_created",
                        "ix_agent_runs_key_created")),
        ("agent_guardrail_bindings",
         ("ix_agent_guardrail_bindings_policy",)),
        ("agent_kb_bindings", ("ix_agent_kb_bindings_kb",)),
        ("agent_tool_bindings", ("ix_agent_tool_bindings_tool",)),
        ("agent_versions", ("uq_agent_versions_open_draft",
                            "ix_agent_versions_agent_status")),
        ("agents", ("uq_agents_user_name", "uq_agents_org_name",
                    "ix_agents_user", "ix_agents_org", "ix_agents_created")),
        ("tool_invocations", ("ix_tool_invocations_tool_created",
                              "ix_tool_invocations_user_created")),
        ("tool_credentials", ()),
        ("tools", ("uq_tools_user_name", "uq_tools_org_name",
                   "ix_tools_user", "ix_tools_org", "ix_tools_kind")),
        ("mcp_servers", ("uq_mcp_servers_user_name",
                         "uq_mcp_servers_org_name",
                         "ix_mcp_servers_user", "ix_mcp_servers_org")),
        ("secret_access_events", ("ix_secret_access_events_secret_created",)),
        ("secret_versions", ("ix_secret_versions_secret",)),
        ("secrets", ("uq_secrets_user_name", "uq_secrets_org_name",
                     "ix_secrets_user", "ix_secrets_org",
                     "ix_secrets_created")),
    ):
        for index in indexes:
            op.drop_index(index, table_name=table)
    op.drop_column("agents", "active_version_id")
    for table in ("agent_grants", "agent_approvals",
                  "agent_steps", "agent_runs", "agent_guardrail_bindings",
                  "agent_kb_bindings", "agent_tool_bindings",
                  "agent_versions", "agents", "tool_invocations",
                  "tool_credentials", "tools",
                  "mcp_servers", "secret_access_events",
                  "secret_versions", "secrets"):
        op.drop_table(table)
