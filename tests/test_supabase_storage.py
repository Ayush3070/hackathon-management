"""Supabase Storage backend, with the REST API mocked (tests/fake_storage.py).
Runs on whichever database the suite is using (SQLite by default, Postgres with TEST_DATABASE_URL)."""
import io
import os
import shutil
import tempfile
import zipfile
from urllib.parse import urlparse, parse_qs

import pytest

from conftest import reset_database
from fake_storage import FakeSupabaseStorage
import app as app_module
import storage

SB_URL = "https://abcd1234.supabase.co"
SB_KEY = "service-role-SECRET-do-not-leak-0123456789"
SB_BUCKET = "submissions"


@pytest.fixture
def sb(monkeypatch):
    db_fd, tmp_db = tempfile.mkstemp(suffix=".db")
    upload_dir = tempfile.mkdtemp()
    cache_dir = tempfile.mkdtemp()
    monkeypatch.setenv("TECHFEST_DB", tmp_db)
    monkeypatch.setenv("UPLOAD_DIR", upload_dir)
    monkeypatch.setenv("SUPABASE_URL", SB_URL)
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", SB_KEY)
    monkeypatch.setenv("SUPABASE_BUCKET", SB_BUCKET)
    reset_database()
    app = app_module.create_app()
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    store = app.extensions["storage"]
    assert isinstance(store, storage.SupabaseStorage)
    fake = FakeSupabaseStorage(SB_URL, SB_KEY, SB_BUCKET)
    store.session = fake
    store.cache_dir = cache_dir
    client = app.test_client()
    client.fake = fake
    client.upload_dir = upload_dir
    client.flask_app = app
    yield client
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


def _submit_zip(c, files=None, event=3):
    return c.post(f"/events/{event}/submit", data=dict(
        project_title="Bot", upload_mode="zip",
        project_zip=(_zip(files or {"bot/app.py": "print('hi')", "bot/README.md": "# bot"}), "bot.zip")),
        content_type="multipart/form-data", follow_redirects=True)


def _sub(c):
    return c.get("/api/team/submissions").get_json()["submissions"][0]


def _admin(c):
    c.get("/logout")
    c.post("/admin/login", data=dict(username="admin", password="techfest@admin"))


def test_backend_selection(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", SB_URL)
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", SB_KEY)
    monkeypatch.setenv("SUPABASE_BUCKET", SB_BUCKET)
    assert isinstance(storage.from_env("/tmp/x"), storage.SupabaseStorage)
    monkeypatch.delenv("SUPABASE_BUCKET")
    assert isinstance(storage.from_env("/tmp/x"), storage.LocalStorage)  # all three or nothing
    assert SB_KEY not in repr(storage.SupabaseStorage(SB_URL, SB_KEY, SB_BUCKET))


def test_service_key_never_in_config_or_pages(sb):
    assert all(SB_KEY not in str(v) for v in sb.flask_app.config.values())
    assert sb.flask_app.config["STORAGE_BACKEND"] == "supabase"
    _register(sb)
    sb.post("/events/3/join")
    _submit_zip(sb)
    sid = _sub(sb)["id"]
    pages = ["/", "/events", "/dashboard", f"/projects/{sid}", f"/projects/{sid}/file?path=bot/app.py",
             "/events/3/submit", "/api/team/submissions"]
    for p in pages:
        assert SB_KEY.encode() not in sb.get(p).data, p
    r = sb.get(f"/projects/{sid}/download")
    assert SB_KEY not in r.headers["Location"]
    _admin(sb)
    for p in ["/admin", "/admin/events/3/scores", "/admin/judges"]:
        assert SB_KEY.encode() not in sb.get(p).data, p


def test_zip_upload_goes_to_private_bucket(sb):
    _register(sb)
    sb.post("/events/3/join")
    r = _submit_zip(sb)
    assert b"Project saved" in r.data
    sub = _sub(sb)
    assert len(sb.fake.objects) == 1
    name, data = next(iter(sb.fake.objects.items()))
    assert name.endswith(".zip") and zipfile.is_zipfile(io.BytesIO(data))
    assert sub["file_size"] == len(data)
    assert os.listdir(sb.upload_dir) == []           # nothing written to local disk
    page = sb.get(f"/projects/{sub['id']}").data      # judges' file browser reads from the bucket
    assert b"bot/app.py" in page
    assert b"print(&#39;hi&#39;)" in sb.get(f"/projects/{sub['id']}/file?path=bot/app.py").data


def test_folder_upload_is_zipped_then_stored(sb):
    _register(sb)
    sb.post("/events/3/join")
    r = sb.post("/events/3/submit", data={
        "upload_mode": "folder",
        "project_folder": [(io.BytesIO(b"x=1"), "main.py"), (io.BytesIO(b"junk"), "index.js")],
        "folder_paths": ["proj/src/main.py", "proj/node_modules/lib/index.js"],
    }, content_type="multipart/form-data", follow_redirects=True)
    assert b"Project saved" in r.data
    (data,) = sb.fake.objects.values()
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert zf.namelist() == ["proj/src/main.py"]
    assert _sub(sb)["original_name"] == "proj.zip"


def test_download_redirects_to_short_lived_signed_url(sb):
    _register(sb)
    sb.post("/events/3/join")
    _submit_zip(sb)
    sub = _sub(sb)
    r = sb.get(f"/projects/{sub['id']}/download")
    assert r.status_code == 302
    loc = urlparse(r.headers["Location"])
    assert f"{loc.scheme}://{loc.netloc}" == SB_URL
    assert loc.path.startswith(f"/storage/v1/object/sign/{SB_BUCKET}/")
    q = parse_qs(loc.query)
    assert q["token"][0].startswith("tok-")
    assert q["download"][0] == "HF26-0001_bot.zip"
    assert sb.fake.signed[-1][1] == 60                 # SIGNED_URL_TTL default: 60 seconds
    assert r.headers["Cache-Control"] == "no-store"


def test_download_permissions_unchanged(sb):
    _register(sb)
    sb.post("/events/3/join")
    _submit_zip(sb)
    sid = _sub(sb)["id"]
    sb.get("/logout")
    _register(sb, team="Rivals", email="r@example.com")
    n_signed = len(sb.fake.signed)
    assert sb.get(f"/projects/{sid}/download").status_code == 403    # another team
    _admin(sb)
    sb.post("/admin/judges", data=dict(name="J1", email="j1@example.com", password="password123"))
    sb.post("/admin/judges", data=dict(name="J2", email="j2@example.com", password="password123"))
    sb.post("/admin/judges/assign", data=dict(judge_id=1, event_id=["3"]))
    sb.post("/admin/judges/assign", data=dict(judge_id=2, event_id=["1"]))
    assert sb.get(f"/projects/{sid}/download").status_code == 302    # admin
    sb.get("/logout")
    sb.post("/judge/login", data=dict(email="j2@example.com", password="password123"))
    before = len(sb.fake.signed)
    assert sb.get(f"/projects/{sid}/download").status_code == 403    # judge, not assigned
    assert len(sb.fake.signed) == before                              # no URL was ever minted
    sb.get("/judge/logout")
    sb.post("/judge/login", data=dict(email="j1@example.com", password="password123"))
    assert sb.get(f"/projects/{sid}/download").status_code == 302    # assigned judge
    assert len(sb.fake.signed) > n_signed


def test_anonymous_download_is_refused(sb):
    _register(sb)
    sb.post("/events/3/join")
    _submit_zip(sb)
    sid = _sub(sb)["id"]
    sb.get("/logout")
    n = len(sb.fake.signed)
    assert sb.get(f"/projects/{sid}/download").status_code == 403
    assert len(sb.fake.signed) == n


def test_replacing_or_withdrawing_deletes_old_object(sb):
    _register(sb)
    sb.post("/events/3/join")
    _submit_zip(sb)
    first = set(sb.fake.objects)
    _submit_zip(sb, {"v2/main.py": "print(2)"})
    assert len(sb.fake.objects) == 1 and set(sb.fake.objects) != first
    sb.post("/events/3/leave")
    assert sb.fake.objects == {}


def test_storage_outage_shows_friendly_error(sb):
    _register(sb)
    sb.post("/events/3/join")
    sb.fake.fail_uploads = True
    r = _submit_zip(sb)
    assert b"Couldn" in r.data and b"store your upload" in r.data
    assert sb.get("/api/team/submissions").get_json()["submissions"] == []


def test_upload_limit_is_50_mb_by_default(sb):
    assert sb.flask_app.config["MAX_UPLOAD_MB"] == 50
    assert sb.flask_app.config["MAX_CONTENT_LENGTH"] == 50 * 1024 * 1024


def test_oversized_upload_is_rejected_before_storage(sb):
    sb.flask_app.config["MAX_CONTENT_LENGTH"] = 1024
    _register(sb)
    sb.post("/events/3/join")
    r = sb.post("/events/3/submit", data=dict(
        upload_mode="zip", project_zip=(_zip({"big.bin": os.urandom(4096)}), "big.zip")),
        content_type="multipart/form-data")
    assert r.status_code in (302, 413)
    assert sb.fake.objects == {}
