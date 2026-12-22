"""sandi awal wajib diganti dan kode pasang node

Revision ID: b7c2f09e4d18
Revises: a9d4e7f1c235
Create Date: 2026-12-23 15:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b7c2f09e4d18"
down_revision = "a9d4e7f1c235"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "pengguna",
        sa.Column("wajib_ganti_sandi", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("node", sa.Column("alamat", sa.String(64)))
    op.add_column("node", sa.Column("kode_pasang_hash", sa.String(64)))
    op.add_column("node", sa.Column("kode_pasang_sampai", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("node", "kode_pasang_sampai")
    op.drop_column("node", "kode_pasang_hash")
    op.drop_column("node", "alamat")
    op.drop_column("pengguna", "wajib_ganti_sandi")
