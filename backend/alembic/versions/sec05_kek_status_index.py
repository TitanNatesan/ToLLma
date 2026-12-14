"""SEC-05 KEK status counts: index providers.credentials_kek_id.

Revision ID: sec05_kek_status_index
Revises: db12_index_debt_close

Additive only (drill, no prod rotation): one btree index so
GET /kek/status rows-per-version counts stay indexed. No column, no
backfill, no data rewrite — providers.credentials_kek_id already carries
the version tag (String(32), default/server_default 'v1', NOT NULL) and
the ciphertext envelope kid stays authoritative at decrypt.

Downgrade drops the index.
"""
from collections.abc import Sequence

from alembic import op

revision: str = 'sec05_kek_status_index'
down_revision: str | None = 'db12_index_debt_close'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_providers_credentials_kek_id", "providers", ["credentials_kek_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_providers_credentials_kek_id", table_name="providers")
