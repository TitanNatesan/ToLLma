"""SEC-04 versioned credential encryption: KEK id columns.

Revision ID: sec04_credential_kek
Revises: 1cc5e1d21232

Additive only — no deletes, no data rewrite:
- providers.credentials_kek_id (String(32), default/server_default 'v1').
- secret_versions.kek_id (String(32), default/server_default 'v1').

All pre-rotation blobs are legacy (unenveloped) Fernet sealed by the
SECRET_KEY-derived key = KEK 'v1', so the backfill value 'v1' is exact
(PG fills existing rows via the server_default; the explicit UPDATE is a
belt-and-braces no-op). version_no stays the material version, NOT the KEK.
The ciphertext envelope kid is authoritative at decrypt; these columns are
bookkeeping for rotation audits and offline re-encryption batching.

Downgrade drops both columns (ciphertext envelopes are unaffected).
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'sec04_credential_kek'
down_revision: str | None = '1cc5e1d21232'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "providers",
        sa.Column("credentials_kek_id", sa.String(32),
                  server_default="v1", nullable=False),
    )
    op.add_column(
        "secret_versions",
        sa.Column("kek_id", sa.String(32),
                  server_default="v1", nullable=False),
    )
    op.execute(sa.text(
        "UPDATE providers SET credentials_kek_id = 'v1' "
        "WHERE credentials_kek_id IS NULL"))
    op.execute(sa.text(
        "UPDATE secret_versions SET kek_id = 'v1' WHERE kek_id IS NULL"))


def downgrade() -> None:
    op.drop_column("secret_versions", "kek_id")
    op.drop_column("providers", "credentials_kek_id")
