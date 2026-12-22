"""indeks event dan kesehatan perangkat menurut waktu

Revision ID: f3b8d6c0e124
Revises: e2a7c5b9d013
Create Date: 2026-12-23 12:00:00
"""

from __future__ import annotations

from alembic import op

revision = "f3b8d6c0e124"
down_revision = "e2a7c5b9d013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_event_node_type_ts", "event_node", ["type", "ts"])
    op.create_index("ix_kesehatan_node_ts", "kesehatan_perangkat", ["node_id", "ts"])


def downgrade() -> None:
    op.drop_index("ix_kesehatan_node_ts", "kesehatan_perangkat")
    op.drop_index("ix_event_node_type_ts", "event_node")
