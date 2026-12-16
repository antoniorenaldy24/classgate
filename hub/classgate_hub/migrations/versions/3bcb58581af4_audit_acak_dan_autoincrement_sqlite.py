"""audit acak dan autoincrement sqlite

Revision ID: 3bcb58581af4
Revises: 9ce2e25c01d9
Create Date: 2026-12-16 19:20:30.895867
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "3bcb58581af4"
down_revision = "9ce2e25c01d9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "kehadiran_sesi",
        sa.Column("audit_acak", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("kehadiran_sesi", sa.Column("audit_ada", sa.Boolean(), nullable=True))
    if op.get_bind().dialect.name == "sqlite":
        for table in (
            "karantina_event",
            "koreksi_kehadiran",
            "kesehatan_perangkat",
            "log_audit",
        ):
            with op.batch_alter_table(table) as batch_op:
                batch_op.alter_column(
                    "id",
                    existing_type=sa.BigInteger(),
                    type_=sa.Integer(),
                    existing_nullable=False,
                    autoincrement=True,
                )


def downgrade() -> None:
    op.drop_column("kehadiran_sesi", "audit_ada")
    op.drop_column("kehadiran_sesi", "audit_acak")
    if op.get_bind().dialect.name == "sqlite":
        for table in (
            "karantina_event",
            "koreksi_kehadiran",
            "kesehatan_perangkat",
            "log_audit",
        ):
            with op.batch_alter_table(table) as batch_op:
                batch_op.alter_column(
                    "id",
                    existing_type=sa.Integer(),
                    type_=sa.BigInteger(),
                    existing_nullable=False,
                    autoincrement=True,
                )
