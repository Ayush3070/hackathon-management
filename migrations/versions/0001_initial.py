"""initial schema: teams, members, events, registrations, scores, audit log, reset tokens

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-11 00:00:00.000000

Runs on SQLite and Postgres. The statements live in models.MIGRATIONS (all
IF NOT EXISTS), so this is safe on a database the app has already created.
"""
from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    from models import alembic_apply
    alembic_apply(op, revision)


def downgrade():
    for t in ("password_reset_tokens", "audit_log", "scores", "registrations", "events", "members", "teams"):
        op.execute(f"DROP TABLE IF EXISTS {t}")
    op.execute("DELETE FROM schema_migrations WHERE version = '0001_initial'")
