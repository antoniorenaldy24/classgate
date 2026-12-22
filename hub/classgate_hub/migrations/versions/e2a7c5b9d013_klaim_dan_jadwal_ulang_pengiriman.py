"""klaim dan jadwal ulang pengiriman WhatsApp

Revision ID: e2a7c5b9d013
Revises: c4d81f0a7b36
Create Date: 2026-12-23 11:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "e2a7c5b9d013"
down_revision = "c4d81f0a7b36"
branch_labels = None
depends_on = None

_COLUMNS = ("kirim_mulai_pada", "coba_lagi_pada")


def upgrade() -> None:
    for name in _COLUMNS:
        op.add_column(
            "notifikasi_outbox", sa.Column(name, sa.DateTime(timezone=True), nullable=True)
        )


def downgrade() -> None:
    for name in reversed(_COLUMNS):
        op.drop_column("notifikasi_outbox", name)
