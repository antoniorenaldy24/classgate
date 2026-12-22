"""perintah dan versi konfigurasi node, tiket perangkat tanpa siswa

Revision ID: c4d81f0a7b36
Revises: a7f6ebed3620
Create Date: 2026-12-23 08:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c4d81f0a7b36"
down_revision = "a7f6ebed3620"
branch_labels = None
depends_on = None

_TIKET = (("siswa_id", sa.String(64)), ("sesi_id", sa.String(80)), ("oleh", sa.Uuid()))


def upgrade() -> None:
    op.add_column("node", sa.Column("config_hash", sa.String(64), nullable=True))
    op.add_column("node", sa.Column("perintah", sa.JSON(), nullable=False, server_default="[]"))
    with op.batch_alter_table("tiket_koreksi") as batch_op:
        for name, type_ in _TIKET:
            batch_op.alter_column(name, existing_type=type_, nullable=True)
        batch_op.add_column(sa.Column("node_id", sa.String(80), nullable=True))
        batch_op.create_foreign_key("fk_tiket_koreksi_node_id", "node", ["node_id"], ["id"])


def downgrade() -> None:
    op.execute("DELETE FROM tiket_koreksi WHERE jenis <> 'KOREKSI'")
    with op.batch_alter_table("tiket_koreksi") as batch_op:
        batch_op.drop_constraint("fk_tiket_koreksi_node_id", type_="foreignkey")
        batch_op.drop_column("node_id")
        for name, type_ in _TIKET:
            batch_op.alter_column(name, existing_type=type_, nullable=False)
    op.drop_column("node", "perintah")
    op.drop_column("node", "config_hash")
