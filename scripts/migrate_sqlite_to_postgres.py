"""
Copy an existing HACKFEST SQLite database (techfest.db) into Postgres (Neon / Supabase / any),
keeping every id, then reset the id sequences so new rows continue after the old ones.
Optionally push the local uploads/ folder into the configured bucket (S3_* / R2, or SUPABASE_*).

    # reads DATABASE_URL / S3_* / SUPABASE_* from .env or the environment
    python scripts/migrate_sqlite_to_postgres.py --sqlite techfest.db
    python scripts/migrate_sqlite_to_postgres.py --sqlite techfest.db --push-uploads --upload-dir uploads

Options
  --database-url URL   target (default: $DATABASE_URL). Neon's pooled or direct connection
                       string works (the direct one, host without -pooler, is a bit safer
                       for a one-off bulk copy); so does a Supabase URL.
  --truncate           empty the target tables first (needed if the app has already
                       started against it and seeded the 4 demo events).
  --push-uploads       upload every submission's zip from --upload-dir to the bucket
                       configured by S3_* (Cloudflare R2 / AWS S3) or SUPABASE_*.
  --uploads-only       skip the database copy, only push uploads.
  --dry-run            show what would be copied, change nothing.

The copy runs in one transaction: either everything lands or nothing does.
"""
import argparse
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# Parent tables first so foreign keys are satisfied.
TABLE_ORDER = ["teams", "members", "events", "registrations", "scores", "audit_log",
               "password_reset_tokens", "judges", "judge_event_assignments", "submissions",
               "judge_scores"]


def _load_env():
    if os.environ.get("HACKFEST_SKIP_DOTENV") != "1":
        try:
            from dotenv import load_dotenv
            load_dotenv(os.path.join(ROOT, ".env"))
        except ImportError:
            pass


def sqlite_tables(src):
    return {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def copy_database(sqlite_path, database_url, truncate=False, dry_run=False, log=print):
    import db as dbmod
    from models import init_db

    if not os.path.exists(sqlite_path):
        raise SystemExit(f"SQLite file not found: {sqlite_path}")
    src = sqlite3.connect(sqlite_path)
    src.row_factory = sqlite3.Row
    have = sqlite_tables(src)

    dst = dbmod.connect(url=database_url)
    if not dst.is_postgres:
        raise SystemExit("Target must be Postgres: pass --database-url or set DATABASE_URL.")
    log(f"target: {dbmod.redact_url(database_url)}")
    init_db(seed=False, conn=dst)  # create tables if needed (idempotent), no demo events

    counts = {}
    try:
        existing = {t: dst.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLE_ORDER}
        if any(existing.values()) and not truncate:
            busy = ", ".join(f"{t}={n}" for t, n in existing.items() if n)
            raise SystemExit(f"Target already has rows ({busy}). Re-run with --truncate to replace them.")
        if truncate and not dry_run:
            dst.execute("TRUNCATE " + ", ".join(TABLE_ORDER) + " RESTART IDENTITY CASCADE")

        for table in TABLE_ORDER:
            if table not in have:
                log(f"  {table:<24} (not in SQLite file, skipped)")
                continue
            src_cols = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
            dst_cols = dst.table_columns(table)
            cols = [c for c in src_cols if c in dst_cols]
            dropped = [c for c in src_cols if c not in dst_cols]
            rows = src.execute(f"SELECT {', '.join(cols)} FROM {table} ORDER BY id").fetchall()
            counts[table] = len(rows)
            log(f"  {table:<24} {len(rows):>6} rows" + (f"  (ignoring columns {dropped})" if dropped else ""))
            if dry_run or not rows:
                continue
            sql = (f"INSERT INTO {table} ({', '.join(cols)}) OVERRIDING SYSTEM VALUE"
                   f" VALUES ({', '.join('?' for _ in cols)})")
            dst.executemany(sql, [tuple(r) for r in rows])

        if not dry_run:
            # Next id = max(id) + 1 (or 1 for an empty table).
            for table in TABLE_ORDER:
                dst.execute(
                    f"SELECT setval(pg_get_serial_sequence('{table}', 'id'),"
                    f" COALESCE((SELECT MAX(id) FROM {table}), 0) + 1, false)")
            # Verify before committing.
            for table, n in counts.items():
                got = dst.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                if got != n:
                    raise RuntimeError(f"row count mismatch in {table}: sqlite={n} postgres={got}")
            dst.commit()
            log("copied and verified; id sequences reset.")
        else:
            dst.rollback()
            log("dry run: nothing written.")
    except BaseException:
        dst.rollback()
        raise
    finally:
        dst.close()
        src.close()
    return counts


def push_uploads(sqlite_path, upload_dir, store=None, dry_run=False, log=print):
    """Upload every submission file referenced in the SQLite DB to the bucket.
    Already-present objects (HTTP 409 'Duplicate') count as done, so re-running is safe."""
    import storage
    if store is None:
        store = storage.from_env(upload_dir)
        if not store.remote:
            raise SystemExit("--push-uploads needs a bucket: set S3_BUCKET + S3_ACCESS_KEY_ID + "
                             "S3_SECRET_ACCESS_KEY (+ S3_ENDPOINT_URL for R2), or the SUPABASE_* trio.")
    src = sqlite3.connect(sqlite_path)
    names = [r[0] for r in src.execute(
        "SELECT DISTINCT file_name FROM submissions WHERE file_name IS NOT NULL AND file_name <> ''")] \
        if "submissions" in sqlite_tables(src) else []
    src.close()
    done = skipped = missing = 0
    for name in names:
        path = os.path.join(upload_dir, name)
        if os.path.basename(name) != name or not os.path.exists(path):
            log(f"  missing locally: {name}")
            missing += 1
            continue
        if dry_run:
            log(f"  would upload {name} ({os.path.getsize(path)} bytes)")
            continue
        with open(path, "rb") as fh:
            data = fh.read()
        try:
            store.save(name, data, "application/zip")
            done += 1
            log(f"  uploaded {name}")
        except storage.StorageError as e:
            if "(409)" in str(e) or "Duplicate" in str(e) or "already exists" in str(e):
                skipped += 1
                log(f"  already in bucket: {name}")
            else:
                raise
    log(f"uploads: {done} uploaded, {skipped} already there, {missing} missing locally")
    return {"uploaded": done, "skipped": skipped, "missing": missing}


def main(argv=None):
    _load_env()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sqlite", default=os.path.join(ROOT, "techfest.db"))
    ap.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    ap.add_argument("--truncate", action="store_true")
    ap.add_argument("--push-uploads", action="store_true")
    ap.add_argument("--uploads-only", action="store_true")
    ap.add_argument("--upload-dir", default=os.environ.get("UPLOAD_DIR", os.path.join(ROOT, "uploads")))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if not a.uploads_only:
        if not a.database_url:
            ap.error("no target: set DATABASE_URL in .env or pass --database-url")
        print(f"copying {a.sqlite} -> Postgres")
        copy_database(a.sqlite, a.database_url, truncate=a.truncate, dry_run=a.dry_run)
    if a.push_uploads or a.uploads_only:
        print(f"pushing {a.upload_dir} -> bucket")
        push_uploads(a.sqlite, a.upload_dir, dry_run=a.dry_run)


if __name__ == "__main__":
    main()
