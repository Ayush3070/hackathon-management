"""v1.4: Neon connection handling, S3-compatible storage (Neon Object Storage / R2, mocked with moto), SMTP reset mail."""
import io
import os
import shutil
import tempfile
import zipfile
from urllib.parse import urlparse, parse_qs

import boto3
import pytest
from moto import mock_aws

from conftest import reset_database
import app as app_module
import db as dbmod
import mailer
import storage

BUCKET = "hackfest-submissions"
KEY_ID = "AKIA-TEST-0000"
SECRET = "r2-secret-DO-NOT-LEAK-abcdef0123456789"


# ------------------------------------------------------------------ Neon URLs
def test_normalize_neon_url():
    u = "postgres://neondb_owner:pw@ep-cool-river-a1b2c3-pooler.ap-southeast-1.aws.neon.tech/neondb"
    out = dbmod.normalize_url(u)
    assert out.startswith("postgresql://") and out.endswith("?sslmode=require")
    full = u.replace("postgres://", "postgresql://") + "?sslmode=require&channel_binding=require"
    assert dbmod.normalize_url(full) == full            # already complete: untouched
    assert dbmod.normalize_url("postgresql://u@localhost/x") == "postgresql://u@localhost/x"  # local: no ssl forced
    assert dbmod.is_neon(u) and not dbmod.is_neon("postgresql://u@localhost/x")
    assert "pw" not in dbmod.redact_url(u)


def test_connect_retries_while_neon_wakes(monkeypatch):
    calls = []

    class FakeConn:
        def close(self):
            pass

    def fake_connect(url, **kw):
        calls.append(url)
        if len(calls) < 3:
            raise dbmod.psycopg.OperationalError("compute is waking up")
        assert kw["prepare_threshold"] is None
        return FakeConn()

    monkeypatch.setattr(dbmod.psycopg, "connect", fake_connect)
    monkeypatch.setattr(dbmod.time, "sleep", lambda s: None)
    d = dbmod.connect(url="postgresql://u:p@ep-x-pooler.us-east-2.aws.neon.tech/neondb")
    assert d.is_postgres and len(calls) == 3 and "sslmode=require" in calls[0]

    calls.clear()
    monkeypatch.setenv("DB_CONNECT_RETRIES", "2")
    def always_fail(url, **kw):
        calls.append(url)
        raise dbmod.psycopg.OperationalError("down")
    monkeypatch.setattr(dbmod.psycopg, "connect", always_fail)
    with pytest.raises(dbmod.psycopg.OperationalError):
        dbmod.connect(url="postgresql://u:p@ep-x.neon.tech/neondb")
    assert len(calls) == 2


# ------------------------------------------------------------------ S3 / R2 storage
@pytest.fixture
def r2(monkeypatch):
    with mock_aws():
        db_fd, tmp_db = tempfile.mkstemp(suffix=".db")
        upload_dir, cache_dir = tempfile.mkdtemp(), tempfile.mkdtemp()
        monkeypatch.setenv("TECHFEST_DB", tmp_db)
        monkeypatch.setenv("UPLOAD_DIR", upload_dir)
        monkeypatch.setenv("S3_BUCKET", BUCKET)
        monkeypatch.setenv("S3_ACCESS_KEY_ID", KEY_ID)
        monkeypatch.setenv("S3_SECRET_ACCESS_KEY", SECRET)
        monkeypatch.setenv("S3_REGION", "us-east-1")
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket=BUCKET)
        reset_database()
        app = app_module.create_app()
        app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        store = app.extensions["storage"]
        assert isinstance(store, storage.S3Storage)
        store.cache_dir = cache_dir
        c = app.test_client()
        c.flask_app, c.store = app, store
        yield c
        os.close(db_fd)
        os.unlink(tmp_db)
        shutil.rmtree(upload_dir, ignore_errors=True)
        shutil.rmtree(cache_dir, ignore_errors=True)


def _zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for k, v in files.items():
            zf.writestr(k, v)
    buf.seek(0)
    return buf


def _register(c, team="Alpha", email="a@example.com"):
    c.post("/register", data=dict(
        team_name=team, institution="College", leader_name="Lead", leader_email=email,
        leader_phone="+91 9999999999", password="password123", password2="password123",
        m_name=["M2"], m_email=[""], m_phone=[""], m_year=["SE"]))


def _objects():
    r = boto3.client("s3", region_name="us-east-1").list_objects_v2(Bucket=BUCKET)
    return [o["Key"] for o in r.get("Contents", [])]


def test_backend_priority(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://x.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "k")
    monkeypatch.setenv("SUPABASE_BUCKET", "b")
    assert isinstance(storage.from_env("/tmp/x"), storage.SupabaseStorage)
    monkeypatch.setenv("S3_BUCKET", BUCKET)
    monkeypatch.setenv("S3_ACCESS_KEY_ID", KEY_ID)
    monkeypatch.setenv("S3_SECRET_ACCESS_KEY", SECRET)
    monkeypatch.setenv("S3_ENDPOINT_URL", "https://abc123.r2.cloudflarestorage.com")
    s = storage.from_env("/tmp/x")
    assert isinstance(s, storage.S3Storage) and SECRET not in repr(s)
    monkeypatch.delenv("S3_SECRET_ACCESS_KEY")
    assert isinstance(storage.from_env("/tmp/x"), storage.SupabaseStorage)  # S3 needs all three


def test_neon_storage_reads_aws_names(monkeypatch):
    """What Neon's Connect -> Storage tab prints, plus S3_BUCKET."""
    monkeypatch.setenv("S3_BUCKET", "submissions")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "nak_live_x")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "nsk_live_y")
    monkeypatch.setenv("AWS_ENDPOINT_URL_S3", "https://br-x.storage.c-2.ap-southeast-1.aws.neon.tech")
    monkeypatch.setenv("AWS_REGION", "ap-southeast-1")
    s = storage.from_env("/tmp/x")
    assert isinstance(s, storage.S3Storage) and "nsk_live_y" not in repr(s)
    assert s.client.meta.region_name == "ap-southeast-1"
    url = s.signed_url("abc.zip", 60, "HF26-0001_p.zip")
    assert url.startswith("https://br-x.storage.c-2.ap-southeast-1.aws.neon.tech/submissions/abc.zip?")  # path-style


def test_zip_goes_to_bucket_and_downloads_by_signed_link(r2):
    assert r2.flask_app.config["STORAGE_BACKEND"] == "s3"
    assert all(SECRET not in str(v) for v in r2.flask_app.config.values())
    _register(r2)
    r2.post("/events/3/join")
    r = r2.post("/events/3/submit", data=dict(
        project_title="Bot", upload_mode="zip",
        project_zip=(_zip({"bot/app.py": "print('hi')", "bot/README.md": "# bot"}), "bot.zip")),
        content_type="multipart/form-data", follow_redirects=True)
    assert b"Project saved" in r.data
    keys = _objects()
    assert len(keys) == 1 and keys[0].endswith(".zip")
    sid = r2.get("/api/team/submissions").get_json()["submissions"][0]["id"]
    page = r2.get(f"/projects/{sid}")                       # zip browsing pulls via the cache
    assert page.status_code == 200 and b"app.py" in page.data
    f = r2.get(f"/projects/{sid}/file?path=bot/app.py")
    assert b"print" in f.data
    d = r2.get(f"/projects/{sid}/download")
    assert d.status_code == 302 and d.headers["Cache-Control"] == "no-store"
    loc = d.headers["Location"]
    q = parse_qs(urlparse(loc).query)
    assert BUCKET in loc and ("X-Amz-Signature" in q or "Signature" in q)
    assert int(q.get("X-Amz-Expires", ["60"])[0]) == 60
    assert "attachment" in q["response-content-disposition"][0]
    assert SECRET not in loc


def test_other_team_cannot_get_signed_link(r2):
    _register(r2)
    r2.post("/events/3/join")
    r2.post("/events/3/submit", data=dict(project_title="Bot", upload_mode="zip",
            project_zip=(_zip({"a.py": "x"}), "a.zip")), content_type="multipart/form-data")
    sid = r2.get("/api/team/submissions").get_json()["submissions"][0]["id"]
    r2.get("/logout")
    _register(r2, team="Beta", email="b@example.com")
    assert r2.get(f"/projects/{sid}/download").status_code in (403, 404)


def test_s3_delete_and_missing(r2):
    st = r2.store
    st.save("abc.zip", b"PK..", "application/zip")
    assert st.download("abc.zip") == b"PK.."
    assert st.local_path("abc.zip")
    st.delete("abc.zip")
    assert st.download("abc.zip") is None and st.local_path("abc.zip") is None
    st.delete("never-existed.zip")  # no error


# ------------------------------------------------------------------ mail
class FakeSMTP:
    sent = []

    def __init__(self, host, port, timeout=None, **kw):
        self.host, self.port = host, port

    def ehlo(self): pass
    def starttls(self, context=None): self.tls = True
    def login(self, u, p): self.user = u
    def send_message(self, msg): FakeSMTP.sent.append(msg)
    def quit(self): pass


@pytest.fixture
def mail_client(monkeypatch):
    FakeSMTP.sent = []
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setenv("SMTP_HOST", "smtp-relay.brevo.com")
    monkeypatch.setenv("SMTP_USER", "me@x.io")
    monkeypatch.setenv("SMTP_PASS", "pw")
    monkeypatch.setenv("MAIL_FROM", "HACKFEST <no-reply@x.io>")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://hackfest.example.org/")
    db_fd, tmp_db = tempfile.mkstemp(suffix=".db")
    monkeypatch.setenv("TECHFEST_DB", tmp_db)
    monkeypatch.setenv("UPLOAD_DIR", tempfile.mkdtemp())
    reset_database()
    app = app_module.create_app()
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    yield app.test_client(), app
    os.close(db_fd)
    os.unlink(tmp_db)


def test_reset_link_is_emailed_not_shown(mail_client):
    c, app = mail_client
    assert app.config["MAIL_ENABLED"] and not app.config["SHOW_RESET_TOKEN"]
    _register(c, email="lead@college.edu")
    c.get("/logout")
    r = c.post("/forgot-password", data=dict(email="lead@college.edu"), follow_redirects=True)
    assert b"reset link has been sent" in r.data and b"/reset-password/" not in r.data
    assert len(FakeSMTP.sent) == 1
    msg = FakeSMTP.sent[0]
    assert msg["To"] == "lead@college.edu"
    body = msg.get_content()
    link = next(w for w in body.split() if w.startswith("https://hackfest.example.org/reset-password/"))
    path = urlparse(link).path
    assert c.get(path).status_code == 200
    r = c.post(path, data=dict(password="newpassword1", password2="newpassword1"), follow_redirects=True)
    c.get("/logout")
    c.post("/login", data=dict(email="lead@college.edu", password="newpassword1"))
    assert c.get("/api/team/submissions").status_code == 200   # logged in with the new password
    # unknown email: same message, nothing sent
    c.post("/forgot-password", data=dict(email="nobody@x.io"))
    assert len(FakeSMTP.sent) == 1


def test_mail_off_without_smtp():
    assert not mailer.enabled() and mailer.send("a@b.c", "s", "b") is False
