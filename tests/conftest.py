"""
Shared test setup.

    pytest                                   # SQLite + local uploads (default)
    TEST_DATABASE_URL=postgresql://postgres@localhost:5433/techfest_test pytest
                                             # same suite against a real Postgres

The Postgres run wipes and recreates the `public` schema of that database before every
test, so point it at a throwaway database (a Neon branch made for testing is fine), never at production.
Supabase Storage and S3/R2 are always mocked (tests/fake_storage.py, moto); no test talks to the network.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Never let a developer's .env point the tests at a real database or bucket.
os.environ["HACKFEST_SKIP_DOTENV"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ["RATELIMIT_ENABLED"] = "false"
for var in ("DATABASE_URL", "SUPABASE_URL", "SUPABASE_SERVICE_KEY", "SUPABASE_BUCKET",
            "S3_BUCKET", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY", "S3_ENDPOINT_URL", "S3_REGION",
            "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_ENDPOINT_URL_S3", "AWS_REGION",
            "SMTP_HOST", "BREVO_API_KEY", "SMTP_USER", "SMTP_PASS", "MAIL_FROM", "PUBLIC_BASE_URL", "TRUST_PROXY"):
    os.environ.pop(var, None)

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "").strip() or None
if TEST_DATABASE_URL:
    os.environ["DATABASE_URL"] = TEST_DATABASE_URL


def reset_database():
    """Fresh, empty Postgres schema (ids restart at 1, as on a new SQLite file)."""
    if not TEST_DATABASE_URL:
        return
    import psycopg
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS public CASCADE")
        conn.execute("CREATE SCHEMA public")


def pytest_report_header(config):
    if TEST_DATABASE_URL:
        import re
        return f"database: Postgres {re.sub(r'(//[^:/@]+:)[^@]+@', r'\\1***@', TEST_DATABASE_URL)}"
    return "database: SQLite (set TEST_DATABASE_URL to run on Postgres)"
