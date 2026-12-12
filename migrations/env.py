"""Alembic environment.

Optional: the app already brings the schema up to date on every start (models.init_db),
using the very same idempotent statements these revisions run. Use Alembic when you
prefer explicit, versioned upgrades:

    alembic -c migrations/alembic.ini upgrade head

Targets Postgres when DATABASE_URL is set (e.g. the Neon pooled URL), otherwise the
SQLite file at TECHFEST_DB (default ./techfest.db next to app.py).
"""
import os
import sys
from logging.config import fileConfig

from alembic import context

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
if os.environ.get("HACKFEST_SKIP_DOTENV") != "1":
    from dotenv import load_dotenv
    load_dotenv(os.path.join(ROOT, ".env"))

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)


def _url():
    pg = (os.environ.get("DATABASE_URL") or "").strip()
    if pg:
        for prefix in ("postgresql+psycopg://", "postgresql://", "postgres://"):
            if pg.startswith(prefix):
                return "postgresql+psycopg://" + pg[len(prefix):]
        return pg
    path = os.environ.get("TECHFEST_DB", os.path.join(ROOT, "techfest.db"))
    return f"sqlite:///{path}"


target_metadata = None


def run_migrations_offline():
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    from sqlalchemy import create_engine, pool
    url = _url()
    # prepare_threshold=None: the Supabase transaction pooler (port 6543) can't hold prepared statements.
    connect_args = {"prepare_threshold": None} if url.startswith("postgresql+psycopg") else {}
    connectable = create_engine(url, poolclass=pool.NullPool, connect_args=connect_args)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
