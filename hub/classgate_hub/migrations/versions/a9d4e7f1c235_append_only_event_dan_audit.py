"""event_node dan log_audit hanya boleh ditambah (INV-12)

Revision ID: a9d4e7f1c235
Revises: f3b8d6c0e124
Create Date: 2026-12-23 13:00:00
"""

from __future__ import annotations

from alembic import op

revision = "a9d4e7f1c235"
down_revision = "f3b8d6c0e124"
branch_labels = None
depends_on = None

_TABLES = ("event_node", "log_audit")


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return  # SQLite hanya untuk pengembangan
    op.execute(
        """
        CREATE FUNCTION tolak_perubahan() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' AND current_user = 'classgate_retensi' THEN
                RETURN OLD;
            END IF;
            RAISE EXCEPTION 'tabel % hanya boleh ditambah', TG_TABLE_NAME
                USING ERRCODE = 'insufficient_privilege';
        END $$
        """
    )
    for table in _TABLES:
        op.execute(
            f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table}"
            " FOR EACH ROW EXECUTE FUNCTION tolak_perubahan()"
        )
        op.execute(
            f"CREATE TRIGGER {table}_tanpa_truncate BEFORE TRUNCATE ON {table}"
            " FOR EACH STATEMENT EXECUTE FUNCTION tolak_perubahan()"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for table in _TABLES:
        op.execute(f"DROP TRIGGER {table}_tanpa_truncate ON {table}")
        op.execute(f"DROP TRIGGER {table}_append_only ON {table}")
    op.execute("DROP FUNCTION tolak_perubahan()")
