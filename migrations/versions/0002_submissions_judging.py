"""judges, judge assignments, project submissions + per-judge scores

Revision ID: 0002_submissions_judging
Revises: 0001_initial
Create Date: 2026-12-12 00:00:00.000000

Runs on SQLite and Postgres. The statements live in models.MIGRATIONS (all
IF NOT EXISTS), so an existing techfest.db or Supabase database upgrades cleanly.
(v1.2's revision referenced judges.id without ever creating `judges`; fixed here.)
"""
from alembic import op

revision = "0002_submissions_judging"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade():
    from models import alembic_apply
    alembic_apply(op, revision)


def downgrade():
    for t in ("judge_scores", "submissions", "judge_event_assignments", "judges"):
        op.execute(f"DROP TABLE IF EXISTS {t}")
    op.execute("DELETE FROM schema_migrations WHERE version = '0002_submissions_judging'")
