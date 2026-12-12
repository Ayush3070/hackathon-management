"""
One small database API over two engines.

* DATABASE_URL set   -> PostgreSQL through psycopg 3 (Neon's pooled connection string is the
                        recommended setup; Supabase or any other Postgres works too)
* DATABASE_URL unset -> SQLite file at TECHFEST_DB (local dev and the test suite)

App code always writes SQLite-flavoured SQL with `?` placeholders. This module hides
the differences:

  placeholders      `?` is rewritten to `%s` for Postgres (string literals are left alone,
                    a literal `%` is escaped).
  new ids           `db.insert(sql, params)` returns the new id: lastrowid on SQLite,
                    `RETURNING id` on Postgres.
  INSERT OR IGNORE  rewritten to `INSERT ... ON CONFLICT DO NOTHING` on Postgres.
  upserts           `db.upsert(table, values, conflict=[...], update=[...])` writes
                    `ON CONFLICT (...) DO UPDATE SET col=excluded.col` (valid on both).
                    `INSERT OR REPLACE` has no safe Postgres equivalent without a conflict
                    target, so it raises and points you to upsert().
  rows              every row is a `Row`: r["name"], r[0], dict(r), r.keys() all work,
                    exactly like sqlite3.Row, on both engines.
  types             Python datetime/date params are stored as ISO-8601 text and bools as
                    0/1 (the schema keeps timestamps as TEXT and flags as INTEGER on both
                    engines, so values round-trip identically). Values coming back from
                    Postgres are normalised: Decimal -> float, datetime/date -> ISO text.

Connections are opened lazily, one per request (flask.g), and closed on teardown.
Neon's pooled endpoint (host with `-pooler`) and the Supabase pooler both run PgBouncer in
transaction mode, so server-side prepared statements are disabled (prepare_threshold=None).
Neon suspends an idle database after a few minutes; the first connection afterwards can take
a second or two, so connect() retries a few times before giving up (DB_CONNECT_RETRIES).
"""
import os
import re
import sqlite3
import time
from datetime import date, datetime
from decimal import Decimal

try:  # psycopg is only needed when DATABASE_URL is set
    import psycopg
except ImportError:  # pragma: no cover
    psycopg = None


# ----------------------------------------------------------------- config
def database_url():
    return (os.environ.get("DATABASE_URL") or "").strip() or None


def normalize_url(url):
    """Accept the URL as Neon/Heroku-style dashboards print it:
    * `postgres://` -> `postgresql://`
    * a hosted Postgres (neon.tech, supabase) with no sslmode gets `sslmode=require`."""
    if not url:
        return url
    url = url.strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if "sslmode=" not in url and re.search(r"@[^/]*(neon\.tech|supabase\.(co|com))", url):
        url += ("&" if "?" in url else "?") + "sslmode=require"
    return url


def is_neon(url=None):
    url = url if url is not None else (database_url() or "")
    return bool(re.search(r"@[^/]*neon\.tech", url))


def engine():
    return "postgres" if database_url() else "sqlite"


def sqlite_path():
    import models
    return models.DB_PATH or os.environ.get("TECHFEST_DB") or "techfest.db"


# ----------------------------------------------------------------- rows
class Row:
    """sqlite3.Row look-alike that both engines return: index by name or position,
    dict(row), row.keys(), iteration over values."""
    __slots__ = ("_keys", "_vals", "_idx")

    def __init__(self, keys, vals):
        self._keys = keys
        self._vals = tuple(vals)
        self._idx = {k: i for i, k in enumerate(keys)}

    def __getitem__(self, key):
        if isinstance(key, (int, slice)):
            return self._vals[key]
        try:
            return self._vals[self._idx[key]]
        except KeyError:
            raise IndexError(f"No item with that key: {key!r}") from None

    def get(self, key, default=None):
        i = self._idx.get(key)
        return default if i is None else self._vals[i]

    def keys(self):
        return list(self._keys)

    def __iter__(self):
        return iter(self._vals)

    def __len__(self):
        return len(self._vals)

    def __contains__(self, key):  # `"name" in row` checks columns, like a dict
        return key in self._idx

    def __eq__(self, other):
        if isinstance(other, Row):
            return self._keys == other._keys and self._vals == other._vals
        return NotImplemented

    def __hash__(self):
        return hash(self._vals)

    def __repr__(self):
        return f"Row({dict(zip(self._keys, self._vals))!r})"


def _norm_out(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, datetime):
        return v.isoformat(timespec="seconds")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, memoryview):
        return bytes(v)
    return v


def _norm_in(v):
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, datetime):
        return v.isoformat(timespec="seconds")
    if isinstance(v, date):
        return v.isoformat()
    return v


def _norm_params(params):
    if params is None:
        return ()
    if isinstance(params, dict):
        return {k: _norm_in(v) for k, v in params.items()}
    return tuple(_norm_in(v) for v in params)


def _sqlite_row_factory(cursor, values):
    return Row([d[0] for d in cursor.description], values)


def _pg_row_factory(cursor):
    desc = cursor.description
    if desc is None:
        return lambda values: values
    keys = [d.name for d in desc]
    return lambda values: Row(keys, [_norm_out(v) for v in values])


# ----------------------------------------------------------------- SQL translation
_TOKEN_RE = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|--[^\n]*|\?")
_OR_IGNORE_RE = re.compile(r"^\s*INSERT\s+OR\s+IGNORE\s+", re.I)
_OR_REPLACE_RE = re.compile(r"^\s*(INSERT\s+OR\s+REPLACE|REPLACE)\s+INTO\s", re.I)


def to_postgres(sql, has_params=True):
    """Translate the app's SQLite-flavoured SQL to Postgres. With parameters, psycopg
    reads every `%` as a placeholder (even inside string literals), so literal `%` is
    doubled; without parameters the query is sent as-is."""
    if _OR_REPLACE_RE.match(sql):
        raise ValueError("INSERT OR REPLACE is SQLite-only; use db.upsert(...) instead.")
    ignore = bool(_OR_IGNORE_RE.match(sql))
    if ignore:
        sql = _OR_IGNORE_RE.sub("INSERT ", sql, count=1)

    if has_params:
        sql = sql.replace("%", "%%")

    def repl(m):
        tok = m.group(0)
        return "%s" if tok == "?" else tok  # quoted literal / identifier / comment untouched

    sql = _TOKEN_RE.sub(repl, sql)
    if ignore:
        sql = sql.rstrip().rstrip(";")
        if not re.search(r"\bON\s+CONFLICT\b", sql, re.I):
            sql += " ON CONFLICT DO NOTHING"
    return sql


def split_statements(script):
    """Split a DDL script on semicolons that are outside quotes/comments."""
    out, buf, i, n = [], [], 0, len(script)
    while i < n:
        c = script[i]
        if c in ("'", '"'):
            j = i + 1
            while j < n:
                if script[j] == c:
                    if j + 1 < n and script[j + 1] == c:
                        j += 2
                        continue
                    break
                j += 1
            buf.append(script[i:j + 1]); i = j + 1; continue
        if script.startswith("--", i):
            j = script.find("\n", i)
            j = n if j == -1 else j
            i = j; continue  # drop comments
        if c == ";":
            stmt = "".join(buf).strip()
            if stmt:
                out.append(stmt)
            buf = []; i += 1; continue
        buf.append(c); i += 1
    stmt = "".join(buf).strip()
    if stmt:
        out.append(stmt)
    return out


# ----------------------------------------------------------------- connection wrapper
class Database:
    """Thin wrapper with the same surface the app used on sqlite3.Connection
    (execute / executemany / commit / rollback / close) plus insert() and upsert()."""

    def __init__(self, conn, kind):
        self.conn = conn
        self.engine = kind

    @property
    def is_postgres(self):
        return self.engine == "postgres"

    def _sql(self, sql, has_params=True):
        return to_postgres(sql, has_params) if self.is_postgres else sql

    def execute(self, sql, params=()):
        params = _norm_params(params)
        if self.is_postgres:
            cur = self.conn.cursor()
            cur.execute(self._sql(sql, bool(params)), params or None)
            return cur
        return self.conn.execute(sql, params)

    def executemany(self, sql, seq):
        seq = [_norm_params(p) for p in seq]
        if self.is_postgres:
            cur = self.conn.cursor()
            if seq:
                cur.executemany(self._sql(sql), seq)
            return cur
        return self.conn.executemany(sql, seq)

    def executescript(self, script):
        """Run a multi-statement DDL script (no parameters)."""
        if self.is_postgres:
            with self.conn.cursor() as cur:
                for stmt in split_statements(script):
                    cur.execute(stmt)
        else:
            self.conn.executescript(script)

    def insert(self, sql, params=()):
        """Run an INSERT and return the new row's id on either engine."""
        params = _norm_params(params)
        if self.is_postgres:
            q = self._sql(sql, bool(params)).rstrip().rstrip(";")
            if not re.search(r"\bRETURNING\b", q, re.I):
                q += " RETURNING id"
            cur = self.conn.cursor()
            cur.execute(q, params or None)
            row = cur.fetchone()
            return row[0] if row else None
        return self.conn.execute(sql, params).lastrowid

    def upsert(self, table, values, conflict, update=None):
        """INSERT ... ON CONFLICT (conflict) DO UPDATE SET col=excluded.col for `update`
        columns (default: every non-conflict column); DO NOTHING when update=[]."""
        cols = list(values)
        update = [c for c in cols if c not in conflict] if update is None else list(update)
        sql = (f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})"
               f" ON CONFLICT ({', '.join(conflict)}) ")
        sql += ("DO UPDATE SET " + ", ".join(f"{c}=excluded.{c}" for c in update)) if update else "DO NOTHING"
        return self.execute(sql, tuple(values[c] for c in cols))

    def table_columns(self, table):
        if self.is_postgres:
            rows = self.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_schema = current_schema() AND table_name = ? ORDER BY ordinal_position",
                (table,)).fetchall()
            return [r[0] for r in rows]
        return [r[1] for r in self.conn.execute(f"PRAGMA table_info({table})").fetchall()]

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def close(self):
        try:
            self.conn.close()
        except Exception:  # pragma: no cover
            pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_):
        if exc_type:
            self.rollback()
        self.close()


def connect(url=None, path=None):
    """Open a new connection. Postgres when `url` (or DATABASE_URL) is given, else SQLite."""
    url = url if url is not None else database_url()
    if url:
        if psycopg is None:  # pragma: no cover
            raise RuntimeError("DATABASE_URL is set but psycopg is not installed: pip install 'psycopg[binary]'")
        url = normalize_url(url)
        retries = max(1, int(os.environ.get("DB_CONNECT_RETRIES", "3")))
        for attempt in range(retries):
            try:
                conn = psycopg.connect(
                    url,
                    row_factory=_pg_row_factory,
                    prepare_threshold=None,   # PgBouncer (Neon/Supabase pooler) can't keep prepared statements
                    autocommit=False,
                    connect_timeout=int(os.environ.get("DB_CONNECT_TIMEOUT", "10")),
                )
                return Database(conn, "postgres")
            except psycopg.OperationalError:
                # Neon wakes a suspended compute on the first connection; give it a moment.
                if attempt == retries - 1:
                    raise
                time.sleep(0.5 * (2 ** attempt))
    conn = sqlite3.connect(path or sqlite_path())
    conn.row_factory = _sqlite_row_factory
    conn.execute("PRAGMA foreign_keys = ON")
    return Database(conn, "sqlite")


# ----------------------------------------------------------------- per-request handling
def get_db():
    from flask import g
    if "db" not in g:
        g.db = connect()
    return g.db


def close_db(_exc=None):
    from flask import g
    db = g.pop("db", None)
    if db is not None:
        if _exc is not None:
            try:
                db.rollback()
            except Exception:
                pass
        db.close()


def redact_url(url):
    """postgresql://user:secret@host/db -> postgresql://user:***@host/db (for logs)."""
    return re.sub(r"(//[^:/@]+:)[^@]+@", r"\1***@", url or "")
