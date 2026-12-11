"""DB-12 index debt: 29 missing FK indexes, 2 security_audit actor indexes,
and the redundant key_routing_configs index drop.

Revision ID: db12_index_debt_close
Revises: db02_db11_missing_fk_indexes

Re-derived from the live catalog with a read-only anti-join (FK constraint
columns vs. leading index columns, excluding partial/invalid indexes). 209 FK
constraints total; 29 had no usable supporting index. Two of them
(agent_grants.agent_id, memberships.org_id) are only ``leading`` columns of
PARTIAL unique indexes (``WHERE ... IS NOT NULL`` / ``WHERE is_deleted =
false``), which PostgreSQL cannot use for RI checks because the RI queries'
predicates do not imply the partial predicate -- hence they are included
here. The remaining 27 match the DB-02/DB-11 report.

Also:
- security_audit.actor_org_id and actor_key_id have no index (not FK-backed).
- key_routing_configs carried an exact duplicate index pair:
  uq_key_routing_configs_key (unique constraint index) and
  ix_key_routing_configs_key (plain). Proven identical via pg_index
  (same indkey/indclass/indcollation/indoption, both non-partial btree on
  (api_key_id)); the plain ix_ one is dropped, the unique constraint index
  is kept. Nothing depends on the dropped index (no backing constraint,
  relreplident = 'd').

Index note -- LOCK RISK: plain CREATE INDEX takes a SHARE lock on the table
for the duration of the build: reads proceed, writes (INSERT/UPDATE/DELETE)
block. On the large/hot tables (audit_logs, security_audit,
secret_access_events, generation_runs, conversations, scores, agent_grants,
memberships) the build can take seconds to minutes and stall writers.
Run this revision in a maintenance window / low-traffic period, and watch
pg_stat_activity / pg_locks for lock waits. DROP INDEX takes a brief
ACCESS EXCLUSIVE lock on key_routing_configs.

CONCURRENTLY is impossible here: backend/alembic/env.py wraps migrations in
``context.begin_transaction()`` and CREATE INDEX CONCURRENTLY cannot run
inside a transaction block. Changing env.py is out of scope for this
revision; if zero-downtime is required later, build them out-of-band with
CONCURRENTLY and then mark this revision applied.

Downgrade drops exactly the 31 indexes created here (reverse order) and
recreates ix_key_routing_configs_key.
"""
from collections.abc import Sequence

from alembic import op

revision: str = 'db12_index_debt_close'
down_revision: str | None = 'db02_db11_missing_fk_indexes'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (index name, table, columns) -- alphabetical by index name, stable order.
_INDEXES: tuple[tuple[str, str, list[str]], ...] = (
    ("ix_abuse_reports_assignee", "abuse_reports", ["assignee"]),
    ("ix_agent_grants_agent_id", "agent_grants", ["agent_id"]),
    ("ix_agent_grants_grantee_team_id", "agent_grants", ["grantee_team_id"]),
    ("ix_agent_grants_grantee_user_id", "agent_grants", ["grantee_user_id"]),
    ("ix_agent_versions_created_by", "agent_versions", ["created_by"]),
    ("ix_api_key_model_permissions_provider_id", "api_key_model_permissions", ["provider_id"]),
    ("ix_audit_logs_actor_user_id", "audit_logs", ["actor_user_id"]),
    ("ix_complaints_reporter_user_id", "complaints", ["reporter_user_id"]),
    ("ix_conversations_branch_from_message_id", "conversations", ["branch_from_message_id"]),
    ("ix_conversations_model_id", "conversations", ["model_id"]),
    ("ix_conversations_provider_id", "conversations", ["provider_id"]),
    ("ix_generation_runs_model_id", "generation_runs", ["model_id"]),
    ("ix_generation_runs_provider_id", "generation_runs", ["provider_id"]),
    ("ix_guardrail_triggers_model_id", "guardrail_triggers", ["model_id"]),
    ("ix_incidents_reporter_user_id", "incidents", ["reporter_user_id"]),
    ("ix_invitations_invited_by", "invitations", ["invited_by"]),
    ("ix_invitations_user_id", "invitations", ["user_id"]),
    ("ix_legal_requests_fulfilled_by", "legal_requests", ["fulfilled_by"]),
    ("ix_legal_requests_verified_by", "legal_requests", ["verified_by"]),
    ("ix_membership_permission_sets_set_id", "membership_permission_sets", ["set_id"]),
    ("ix_memberships_org_id", "memberships", ["org_id"]),
    ("ix_permission_sets_created_by", "permission_sets", ["created_by"]),
    ("ix_permission_sets_updated_by", "permission_sets", ["updated_by"]),
    ("ix_prompt_templates_current_version_id", "prompt_templates", ["current_version_id"]),
    ("ix_scores_prompt_log_id", "scores", ["prompt_log_id"]),
    ("ix_secret_access_events_actor_user_id", "secret_access_events", ["actor_user_id"]),
    ("ix_secret_versions_created_by", "secret_versions", ["created_by"]),
    ("ix_secrets_created_by", "secrets", ["created_by"]),
    ("ix_security_audit_actor_key_id", "security_audit", ["actor_key_id"]),
    ("ix_security_audit_actor_org_id", "security_audit", ["actor_org_id"]),
    ("ix_vulnerability_reports_reporter_user_id", "vulnerability_reports", ["reporter_user_id"]),
)

_DUPLICATE_INDEX = ("ix_key_routing_configs_key", "key_routing_configs")


def upgrade() -> None:
    for name, table, columns in _INDEXES:
        op.create_index(name, table, columns)
    op.drop_index(_DUPLICATE_INDEX[0], table_name=_DUPLICATE_INDEX[1])


def downgrade() -> None:
    op.create_index(_DUPLICATE_INDEX[0], _DUPLICATE_INDEX[1], ["api_key_id"])
    for name, table, _columns in reversed(_INDEXES):
        op.drop_index(name, table_name=table)
