"""catatan pengajuan izin

Revision ID: a7f6ebed3620
Revises: 3bcb58581af4
Create Date: 2026-12-16 19:27:19.339933
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "a7f6ebed3620"
down_revision = "3bcb58581af4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("pengajuan_izin", sa.Column("catatan", sa.String(length=500), nullable=True))


def downgrade() -> None:
    op.drop_column("pengajuan_izin", "catatan")
