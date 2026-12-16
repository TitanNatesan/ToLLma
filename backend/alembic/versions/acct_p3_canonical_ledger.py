"""Canonical accounting: usage_ledger + durable hold lifecycle columns.

Revision ID: acct_p3_canonical_ledger
Revises: sec05_kek_status_index
Create Date: 2026-12-16

Additive/non-destructive: creates ``usage_ledger``, backfills it from legacy
``api_request_logs`` / ``request_logs``, and extends ``budget_holds``. Legacy
tables/columns stay intact as compatibility projections.

Design notes:
* Backfill runs in keyset-paginated batches (newest-first, so duplicate legacy
  request_ids deterministically keep the latest ``(created_at, id)`` row) and
  happens before any ``budget_holds`` DDL, minimizing lock overlap.
* Non-unique/query indexes on ``usage_ledger`` are built after the backfill and
  BEFORE ``_extend_budget_holds`` so the ACCESS EXCLUSIVE lock acquired by the
  ``budget_holds`` ALTER TABLE is never held while all 11 ``usage_ledger``
  indexes are built. The unique constraint on ``request_id`` exists from table
  creation because ``ON CONFLICT`` requires it.
* Alembic runs this migration in one transaction (no ``CREATE INDEX
  CONCURRENTLY``: it is illegal inside a transaction). Plain index builds take
  share locks and block writes unless scheduled in a maintenance window for
  large production tables. Check-constraint swaps use ``NOT VALID`` then
  ``VALIDATE CONSTRAINT`` (validation takes a weaker lock than ADD CONSTRAINT
  rewrite), but all DDL locks acquired in the transaction are still held until
  commit; plan a maintenance window when ``budget_holds``/``usage_ledger`` are
  large.
* Synthetic legacy request_ids use namespaces longer than the 64-char legacy
  ``api_request_logs.request_id`` column (request_logs namespace + UUID =
  78 chars; api_request_logs namespace + UUID = 82 chars; both fit 128), so
  generated ids cannot collide with any legacy id (or with each other). The
  prefix ``legacy:canonical-backfill:v1:`` is reserved and rejected by the
  accounting service/API for caller-supplied ledger request ids.
* Historical attribution approximations (documented, deliberately lossy):
  - ``api_request_logs`` rows are backfilled with ``source='public'``
    (legacy public logs do not distinguish public_chat/public_media), force
    ``currency='USD'`` (legacy logs have no currency), and leave split
    ``input_cost``/``output_cost`` NULL because only the legacy total ``cost``
    exists (``total_cost`` carries the amount).
  - ``request_logs`` rows are backfilled as ``source='internal_chat'`` and
    ``endpoint='chat'`` (legacy table has no source/endpoint columns), keep
    their provider/model UUIDs, and join labels from live registry rows
    (labels stay NULL if those rows were hard-deleted).
  - ``api_request_logs`` has no provider/model UUIDs, so the backfill maps
    ``model_id``/``provider_id`` only when a single registry row matches the
    legacy model label (``model_id`` or ``name``), otherwise provider only
    when a single provider matches the legacy provider label; ambiguous
    attribution stays NULL while the label strings are preserved.
* Downgrade is destructive/lossy: it drops ``usage_ledger`` and the new
  ``budget_holds`` columns. Take a backup first. Downgrade refuses to run when
  unprojected/unarchived canonical ledger rows exist OR when new
  ``budget_holds`` lifecycle columns contain data that the legacy columns
  cannot recover (guard reports samples/actionable message). Zero-amount holds
  keep the relaxed ``amount_micros >= 0`` constraint when any zero row exists.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "acct_p3_canonical_ledger"
down_revision: str | None = "sec05_kek_status_index"
branch_labels: dict | None = None
depends_on = None

_BACKFILL_BATCH_SIZE = 2000
# Longer than legacy api_request_logs.request_id (String(64)) by design.
_REQ_LOG_NS = "legacy:canonical-backfill:v1:request_logs:"
_API_LOG_NS = "legacy:canonical-backfill:v1:api_request_logs:"
_UUID_TEXT_LEN = 36
assert len(_REQ_LOG_NS) + _UUID_TEXT_LEN > 64  # 42 + 36 = 78 legacy-proof
assert len(_API_LOG_NS) + _UUID_TEXT_LEN > 64  # 46 + 36 = 82 legacy-proof
assert len(_REQ_LOG_NS) + _UUID_TEXT_LEN <= 128
assert len(_API_LOG_NS) + _UUID_TEXT_LEN <= 128


def _create_usage_ledger() -> None:
    op.create_table(
        "usage_ledger",
        sa.Column("request_id", sa.String(length=128), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=True),
        sa.Column("organization_id", sa.UUID(), nullable=True),
        sa.Column("api_key_id", sa.UUID(), nullable=True),
        sa.Column("provider_id", sa.UUID(), nullable=True),
        sa.Column("model_id", sa.UUID(), nullable=True),
        sa.Column("conversation_id", sa.UUID(), nullable=True),
        sa.Column("message_id", sa.UUID(), nullable=True),
        sa.Column("agent_run_id", sa.UUID(), nullable=True),
        sa.Column("endpoint", sa.String(length=64), nullable=True),
        sa.Column("prompt_tokens", sa.BigInteger(), nullable=True),
        sa.Column("completion_tokens", sa.BigInteger(), nullable=True),
        sa.Column("cache_read_tokens", sa.BigInteger(), nullable=True),
        sa.Column("cache_write_tokens", sa.BigInteger(), nullable=True),
        sa.Column("reasoning_tokens", sa.BigInteger(), nullable=True),
        sa.Column("total_tokens", sa.BigInteger(), nullable=True),
        sa.Column("input_cost", sa.Numeric(precision=20, scale=12), nullable=True),
        sa.Column("output_cost", sa.Numeric(precision=20, scale=12), nullable=True),
        sa.Column("total_cost", sa.Numeric(precision=20, scale=12), nullable=True),
        sa.Column("cache_read_cost", sa.Numeric(precision=20, scale=12), nullable=True),
        sa.Column("cache_write_cost", sa.Numeric(precision=20, scale=12), nullable=True),
        sa.Column("reasoning_cost", sa.Numeric(precision=20, scale=12), nullable=True),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("usage_estimated", sa.Boolean(), nullable=False),
        sa.Column("pricing_version", sa.String(length=128), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("request_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("request_completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(length=48), nullable=True),
        sa.Column("hold_id", sa.UUID(), nullable=True),
        sa.Column("provider_label", sa.String(length=128), nullable=True),
        sa.Column("model_label", sa.String(length=255), nullable=True),
        sa.Column("is_streaming", sa.Boolean(), nullable=False),
        sa.Column("is_regeneration", sa.Boolean(), nullable=False),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        sa.Column("device_type", sa.String(length=32), nullable=True),
        sa.Column("platform", sa.String(length=32), nullable=True),
        sa.Column("browser", sa.String(length=32), nullable=True),
        sa.Column("country", sa.String(length=64), nullable=True),
        sa.Column("city", sa.String(length=128), nullable=True),
        sa.Column("region", sa.String(length=128), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            server_default=sa.text("now()"), nullable=False,
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True),
            server_default=sa.text("now()"), nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("request_id", name="uq_usage_ledger_request_id"),
    )


def _insert_public_batch(bind: sa.engine.Connection, ids: list) -> None:
    bind.execute(
        sa.text(
            """
            WITH batch AS (
                SELECT * FROM api_request_logs WHERE id = ANY(:ids)
            ),
            dedup AS (
                SELECT DISTINCT ON (
                    CASE WHEN request_id IS NULL OR request_id = ''
                         THEN :api_ns || id::text
                         ELSE request_id END
                ) *
                FROM batch
                ORDER BY
                    CASE WHEN request_id IS NULL OR request_id = ''
                         THEN :api_ns || id::text
                         ELSE request_id END,
                    created_at DESC, id DESC
            ),
            resolved AS (
                SELECT d.*,
                    (
                        SELECT (array_agg(m.id))[1]
                        FROM models m
                        WHERE d.model IS NOT NULL AND d.model <> ''
                          AND (m.model_id = d.model OR m.name = d.model)
                        HAVING COUNT(DISTINCT m.id) = 1
                    ) AS resolved_model_id
                FROM dedup d
            )
            INSERT INTO usage_ledger (
                id, created_at, updated_at, request_id, source, status,
                user_id, organization_id, api_key_id, provider_id, model_id,
                provider_label, model_label, endpoint, prompt_tokens,
                completion_tokens, cache_read_tokens, cache_write_tokens,
                reasoning_tokens, total_tokens, input_cost, output_cost,
                total_cost, currency, usage_estimated, latency_ms,
                request_completed_at, error_code, is_streaming,
                is_regeneration, ip_address, user_agent, device_type,
                platform, browser, country, city, region
            )
            SELECT
                gen_random_uuid(), r.created_at, r.updated_at,
                CASE WHEN r.request_id IS NULL OR r.request_id = ''
                     THEN :api_ns || r.id::text ELSE r.request_id END,
                'public', r.status,
                r.user_id, r.org_id, r.api_key_id,
                COALESCE(
                    (SELECT m.provider_id FROM models m WHERE m.id = r.resolved_model_id),
                    CASE WHEN r.provider IS NOT NULL AND r.provider <> '' THEN
                        (
                            SELECT (array_agg(p.id))[1]
                            FROM providers p
                            WHERE lower(p.provider_type::text) = lower(r.provider)
                               OR p.name = r.provider
                            HAVING COUNT(DISTINCT p.id) = 1
                        )
                    END
                ),
                r.resolved_model_id,
                r.provider, r.model, r.endpoint,
                r.input_tokens, r.output_tokens, r.cache_read_tokens,
                r.cache_write_tokens, r.reasoning_tokens, r.total_tokens,
                NULL, NULL, r.cost, 'USD', r.usage_estimated,
                r.latency_ms, COALESCE(r.created_at, r.updated_at),
                r.error_code, r.is_streaming, false,
                r.ip_address, r.user_agent, r.device_type, r.platform,
                r.browser, r.country, r.city, r.region
            FROM resolved r
            ON CONFLICT (request_id) DO NOTHING
            """
        ),
        {"ids": ids, "api_ns": _API_LOG_NS},
    )


def _backfill_public_logs(bind: sa.engine.Connection) -> None:
    last_created = None
    last_id = None
    while True:
        params: dict = {"limit": _BACKFILL_BATCH_SIZE}
        where = ""
        if last_id is not None:
            where = (
                "WHERE created_at < :last_created "
                "OR (created_at = :last_created AND id < :last_id)"
            )
            params.update(last_created=last_created, last_id=last_id)
        page = bind.execute(
            sa.text(
                f"SELECT id, created_at FROM api_request_logs {where} "
                "ORDER BY created_at DESC, id DESC LIMIT :limit"
            ),
            params,
        ).all()
        if not page:
            break
        _insert_public_batch(bind, [row[0] for row in page])
        last_created, last_id = page[-1][1], page[-1][0]


def _insert_request_batch(bind: sa.engine.Connection, ids: list) -> None:
    bind.execute(
        sa.text(
            """
            WITH batch AS (
                SELECT * FROM request_logs WHERE id = ANY(:ids)
            )
            INSERT INTO usage_ledger (
                id, created_at, updated_at, request_id, source, status,
                user_id, organization_id, api_key_id, provider_id, model_id,
                conversation_id, message_id, prompt_tokens, completion_tokens,
                cache_read_tokens, cache_write_tokens, reasoning_tokens,
                total_tokens, input_cost, output_cost, total_cost, currency,
                usage_estimated, latency_ms, request_started_at,
                request_completed_at, error_code, is_regeneration,
                is_streaming, provider_label, model_label, endpoint
            )
            SELECT
                gen_random_uuid(), r.created_at, r.updated_at,
                :req_ns || r.id::text, 'internal_chat', r.status,
                r.user_id, r.org_id, r.api_key_id, r.provider_id, r.model_id,
                r.conversation_id, r.message_id, r.prompt_tokens,
                r.completion_tokens, r.cache_read_tokens,
                r.cache_write_tokens, r.reasoning_tokens, r.total_tokens,
                r.input_cost, r.output_cost, r.total_cost, 'USD',
                r.usage_estimated, r.latency_ms, r.request_started_at,
                COALESCE(r.request_completed_at, r.created_at), r.error_code,
                r.is_regeneration, r.is_streaming,
                LOWER(p.provider_type::text), COALESCE(m.model_id, m.name),
                'chat'
            FROM batch r
            LEFT JOIN providers p ON p.id = r.provider_id
            LEFT JOIN models m ON m.id = r.model_id
            ON CONFLICT (request_id) DO NOTHING
            """
        ),
        {"ids": ids, "req_ns": _REQ_LOG_NS},
    )


def _backfill_request_logs(bind: sa.engine.Connection) -> None:
    last_created = None
    last_id = None
    while True:
        params: dict = {"limit": _BACKFILL_BATCH_SIZE}
        where = ""
        if last_id is not None:
            where = (
                "WHERE created_at < :last_created "
                "OR (created_at = :last_created AND id < :last_id)"
            )
            params.update(last_created=last_created, last_id=last_id)
        page = bind.execute(
            sa.text(
                f"SELECT id, created_at FROM request_logs {where} "
                "ORDER BY created_at DESC, id DESC LIMIT :limit"
            ),
            params,
        ).all()
        if not page:
            break
        _insert_request_batch(bind, [row[0] for row in page])
        last_created, last_id = page[-1][1], page[-1][0]


def _extend_budget_holds() -> None:
    op.add_column("budget_holds", sa.Column("request_fingerprint", sa.String(length=128), nullable=True))
    op.add_column("budget_holds", sa.Column("source", sa.String(length=32), nullable=True))
    op.add_column("budget_holds", sa.Column("user_id", sa.UUID(), nullable=True))
    op.add_column("budget_holds", sa.Column("organization_id", sa.UUID(), nullable=True))
    op.add_column("budget_holds", sa.Column("provider_id", sa.UUID(), nullable=True))
    op.add_column("budget_holds", sa.Column("model_id", sa.UUID(), nullable=True))
    op.add_column("budget_holds", sa.Column("estimated_tokens", sa.BigInteger(), nullable=True))
    op.add_column("budget_holds", sa.Column("actual_tokens", sa.BigInteger(), nullable=True))
    op.add_column("budget_holds", sa.Column("actual_cost_micros", sa.BigInteger(), nullable=True))
    op.add_column("budget_holds", sa.Column("terminal_reason", sa.String(length=64), nullable=True))
    op.create_index("ix_budget_holds_org", "budget_holds", ["organization_id"], unique=False)
    op.create_index("ix_budget_holds_user", "budget_holds", ["user_id"], unique=False)
    op.create_index(
        "ix_budget_holds_provider_id", "budget_holds", ["provider_id"], unique=False
    )
    op.create_index("ix_budget_holds_model_id", "budget_holds", ["model_id"], unique=False)
    op.create_index(
        "ix_budget_holds_status_expires_at",
        "budget_holds",
        ["status", "expires_at"],
        unique=False,
    )
    # Zero-amount holds are valid canonical holds (zero-cost reservations).
    # Swap via NOT VALID + VALIDATE to avoid an ADD CHECK rewrite/scan lock;
    # note the migration transaction still holds earlier DDL locks until commit
    # (maintenance-window caveat documented in the module docstring).
    op.execute(sa.text(
        "ALTER TABLE budget_holds "
        "DROP CONSTRAINT ck_budget_holds_amount_positive"
    ))
    op.execute(sa.text(
        "ALTER TABLE budget_holds ADD CONSTRAINT ck_budget_holds_amount_positive "
        "CHECK (amount_micros >= 0) NOT VALID"
    ))
    op.execute(sa.text(
        "ALTER TABLE budget_holds "
        "VALIDATE CONSTRAINT ck_budget_holds_amount_positive"
    ))

    # Attribution backfill: only touch rows needing values, and never copy a
    # synthetic/deleted scope id into the api_key_id FK. user/org attribution
    # columns are intentionally FK-less historical UUIDs.
    op.execute(
        """
        UPDATE budget_holds h
           SET source = COALESCE(h.source, 'legacy'),
               user_id = CASE
                   WHEN h.scope_type = 'user' AND h.user_id IS NULL
                   THEN h.scope_id ELSE h.user_id END,
               organization_id = CASE
                   WHEN h.scope_type = 'org' AND h.organization_id IS NULL
                   THEN h.scope_id ELSE h.organization_id END,
               api_key_id = CASE
                   WHEN h.scope_type = 'key' AND h.api_key_id IS NULL
                    AND EXISTS (SELECT 1 FROM api_keys k WHERE k.id = h.scope_id)
                   THEN h.scope_id ELSE h.api_key_id END
         WHERE h.source IS NULL
            OR (h.scope_type = 'user' AND h.user_id IS NULL)
            OR (h.scope_type = 'org' AND h.organization_id IS NULL)
            OR (h.scope_type = 'key' AND h.api_key_id IS NULL
                AND EXISTS (SELECT 1 FROM api_keys k WHERE k.id = h.scope_id))
        """
    )


def _create_usage_indexes() -> None:
    # Built after backfill; the request_id unique constraint already exists
    # from table creation (required by ON CONFLICT).
    op.create_index("ix_usage_ledger_created", "usage_ledger", ["created_at"], unique=False)
    op.create_index("ix_usage_ledger_status", "usage_ledger", ["status"], unique=False)
    op.create_index(
        "ix_usage_ledger_org_created", "usage_ledger", ["organization_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_usage_ledger_key_created", "usage_ledger", ["api_key_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_usage_ledger_user_created", "usage_ledger", ["user_id", "created_at"],
        unique=False,
    )
    op.create_index("ix_usage_ledger_hold", "usage_ledger", ["hold_id"], unique=False)
    op.create_index(
        "ix_usage_ledger_provider_model_created", "usage_ledger",
        ["provider_id", "model_id", "created_at"], unique=False,
    )
    op.create_index(
        "ix_usage_ledger_agent_run_id", "usage_ledger", ["agent_run_id"], unique=False
    )
    op.create_index(
        "ix_usage_ledger_conversation_id", "usage_ledger", ["conversation_id"], unique=False
    )
    op.create_index(
        "ix_usage_ledger_error_code", "usage_ledger", ["error_code"], unique=False
    )
    op.create_index("ix_usage_ledger_model_id", "usage_ledger", ["model_id"], unique=False)


def upgrade() -> None:
    _create_usage_ledger()
    bind = op.get_bind()
    # Backfill + build all usage_ledger indexes BEFORE any budget_holds DDL:
    # once _extend_budget_holds acquires ACCESS EXCLUSIVE on budget_holds it
    # must not stay held while 11 usage_ledger indexes are built.
    _backfill_public_logs(bind)
    _backfill_request_logs(bind)
    _create_usage_indexes()
    _extend_budget_holds()


def _unprojected_where() -> str:
    return """
        NOT (
            (left(u.request_id, :req_len) = :req_ns AND EXISTS (
                SELECT 1 FROM request_logs r
                WHERE r.id::text = substr(u.request_id, :req_start)
            ))
            OR (left(u.request_id, :api_len) = :api_ns AND EXISTS (
                SELECT 1 FROM api_request_logs a
                WHERE a.id::text = substr(u.request_id, :api_start)
            ))
            OR EXISTS (
                SELECT 1 FROM api_request_logs a
                WHERE a.request_id = u.request_id
            )
            OR (u.message_id IS NOT NULL AND EXISTS (
                SELECT 1 FROM request_logs r WHERE r.message_id = u.message_id
            ))
            OR EXISTS (
                SELECT 1 FROM outbox_events e
                WHERE e.aggregate = 'usage_ledger'
                  AND e.aggregate_id = u.id::text
                  AND e.type = 'ledger.persisted'
                  AND (
                      (e.payload->>'target' = 'api_request_logs' AND EXISTS (
                          SELECT 1 FROM api_request_logs a
                          WHERE a.id::text = e.payload->>'row_id'
                      ))
                      OR (e.payload->>'target' = 'request_logs' AND EXISTS (
                          SELECT 1 FROM request_logs r
                          WHERE r.id::text = e.payload->>'row_id'
                      ))
                  )
            )
        )
    """


def _guard_downgrade_loss() -> None:
    bind = op.get_bind()
    params = {
        "req_ns": _REQ_LOG_NS,
        "req_len": len(_REQ_LOG_NS),
        "req_start": len(_REQ_LOG_NS) + 1,
        "api_ns": _API_LOG_NS,
        "api_len": len(_API_LOG_NS),
        "api_start": len(_API_LOG_NS) + 1,
    }
    where = _unprojected_where()
    unprojected = int(
        bind.execute(sa.text(f"SELECT count(*) FROM usage_ledger u WHERE {where}"), params).scalar()
        or 0
    )
    if unprojected:
        samples = [
            row[0]
            for row in bind.execute(
                sa.text(
                    f"SELECT u.request_id FROM usage_ledger u WHERE {where} "
                    "ORDER BY u.created_at, u.id LIMIT 5"
                ),
                params,
            ).all()
        ]
        raise RuntimeError(
            "Refusing to downgrade acct_p3_canonical_ledger: "
            f"{unprojected} usage_ledger row(s) are unprojected/unarchived and would be "
            "permanently lost. Back up or export/archive them (e.g. copy usage_ledger to "
            f"backup storage or project them) before downgrading. Samples: {samples}"
        )


_UNRECOVERABLE_HOLD_SQL = """
    (
        request_fingerprint IS NOT NULL
        OR actual_tokens IS NOT NULL
        OR actual_cost_micros IS NOT NULL
        OR terminal_reason IS NOT NULL
        OR provider_id IS NOT NULL
        OR model_id IS NOT NULL
        OR estimated_tokens IS NOT NULL
        OR (source IS NOT NULL AND source <> 'legacy')
        OR (user_id IS NOT NULL
            AND NOT (scope_type = 'user' AND user_id = scope_id))
        OR (organization_id IS NOT NULL
            AND NOT (scope_type = 'org' AND organization_id = scope_id))
    )
"""


def _guard_budget_hold_downgrade_loss() -> None:
    """Refuse lossy downgrade of canonical hold lifecycle data.

    Legacy-backfilled rows are recoverable: upgrade only sets source='legacy'
    and copies scope_id into user_id/organization_id when it matches the
    legacy scope_type, with every actual/fingerprint/provider/model field
    still NULL. Anything beyond that shape cannot be represented by the
    legacy columns and would be silently destroyed by dropping the columns.
    """
    bind = op.get_bind()
    unrecoverable = int(
        bind.execute(sa.text(
            f"SELECT count(*) FROM budget_holds WHERE {_UNRECOVERABLE_HOLD_SQL}"
        )).scalar() or 0
    )
    if unrecoverable:
        samples = [
            {"id": str(row[0]), "scope_type": row[1],
             "request_id": row[2], "source": row[3]}
            for row in bind.execute(sa.text(
                "SELECT id, scope_type, request_id, source FROM budget_holds "
                f"WHERE {_UNRECOVERABLE_HOLD_SQL} ORDER BY created_at, id LIMIT 5"
            )).all()
        ]
        raise RuntimeError(
            "Refusing to downgrade acct_p3_canonical_ledger: "
            f"{unrecoverable} budget_holds row(s) carry canonical lifecycle "
            "data (request_fingerprint/source/actuals/terminal_reason/provider/"
            "model/attribution) that legacy columns cannot recover and would be "
            "permanently lost. Back up or export/archive these holds (or "
            "resolve/null them deliberately) before downgrading. "
            f"Samples: {samples}"
        )


def downgrade() -> None:
    """Destructive/lossy downgrade (take a backup first).

    Refuses when unprojected/unarchived canonical rows would be lost. Rows with
    legacy projections (including backfilled rows) are safe because the legacy
    tables remain intact. Zero-amount holds policy: if any zero row exists the
    relaxed ``amount_micros >= 0`` constraint is kept instead of failing to
    restore ``> 0``.
    """
    _guard_downgrade_loss()
    _guard_budget_hold_downgrade_loss()
    bind = op.get_bind()

    for index in (
        "ix_usage_ledger_model_id",
        "ix_usage_ledger_error_code",
        "ix_usage_ledger_conversation_id",
        "ix_usage_ledger_agent_run_id",
        "ix_usage_ledger_provider_model_created",
        "ix_usage_ledger_hold",
        "ix_usage_ledger_user_created",
        "ix_usage_ledger_key_created",
        "ix_usage_ledger_org_created",
        "ix_usage_ledger_status",
        "ix_usage_ledger_created",
    ):
        op.drop_index(index, table_name="usage_ledger")
    op.drop_table("usage_ledger")

    for index in (
        "ix_budget_holds_status_expires_at",
        "ix_budget_holds_model_id",
        "ix_budget_holds_provider_id",
        "ix_budget_holds_user",
        "ix_budget_holds_org",
    ):
        op.drop_index(index, table_name="budget_holds")
    has_zero = bool(
        bind.execute(
            sa.text("SELECT EXISTS (SELECT 1 FROM budget_holds WHERE amount_micros = 0)")
        ).scalar()
    )
    if not has_zero:
        op.execute(sa.text(
            "ALTER TABLE budget_holds "
            "DROP CONSTRAINT ck_budget_holds_amount_positive"
        ))
        op.execute(sa.text(
            "ALTER TABLE budget_holds ADD CONSTRAINT ck_budget_holds_amount_positive "
            "CHECK (amount_micros > 0) NOT VALID"
        ))
        op.execute(sa.text(
            "ALTER TABLE budget_holds "
            "VALIDATE CONSTRAINT ck_budget_holds_amount_positive"
        ))
    # else: keep relaxed amount_micros >= 0; zero rows cannot satisfy > 0.
    for column in (
        "terminal_reason", "actual_cost_micros", "actual_tokens",
        "estimated_tokens", "model_id", "provider_id", "organization_id",
        "user_id", "source", "request_fingerprint",
    ):
        op.drop_column("budget_holds", column)
