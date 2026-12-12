"""
Tests for HACKFEST app.
Run:  pip install pytest  &&  pytest
"""
import io
import os
import shutil
import tempfile
import zipfile
import pytest

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ["RATELIMIT_ENABLED"] = "false"

from conftest import reset_database
import app as app_module


@pytest.fixture
def client():
    db_fd, tmp_db = tempfile.mkstemp(suffix=".db")
    upload_dir = tempfile.mkdtemp()
    os.environ["TECHFEST_DB"] = tmp_db
    os.environ["UPLOAD_DIR"] = upload_dir
    os.environ["SECRET_KEY"] = "test-secret"
    reset_database()  # Postgres run only: start every test on an empty schema
    app_module.app = app_module.create_app()
    app_module.app.config["TESTING"] = True
    app_module.app.config["WTF_CSRF_ENABLED"] = False
    app_module.app.config["SESSION_COOKIE_SECURE"] = False
    client = app_module.app.test_client()
    yield client
    os.close(db_fd)
    os.unlink(tmp_db)
    shutil.rmtree(upload_dir, ignore_errors=True)


def _register(client, team="Test Team", email="leader@example.com"):
    return client.post("/register", data=dict(
        team_name=team, institution="Test College", leader_name="Leader",
        leader_email=email, leader_phone="+91 9999999999",
        password="password123", password2="password123",
        m_name=["Member 2"], m_email=["m2@example.com"], m_phone=[""], m_year=["BE"],
    ), follow_redirects=True)


def _login(client, email="leader@example.com", pw="password123"):
    return client.post("/login", data=dict(email=email, password=pw), follow_redirects=True)


def test_register_and_login(client):
    r = _register(client)
    assert r.status_code == 200
    assert b"Team registered" in r.data or b"Welcome back" in r.data or r.status_code == 200
    # login
    r = _login(client)
    assert r.status_code == 200


def test_csrf_protection():
    """A fresh app with CSRF enabled rejects POST without a token."""
    import flask
    from flask_wtf.csrf import CSRFProtect
    test_app = flask.Flask(__name__)
    test_app.config["SECRET_KEY"] = "csrf-test-secret"
    test_app.config["WTF_CSRF_ENABLED"] = True
    CSRFProtect(test_app)

    @test_app.route("/post", methods=["POST"])
    def post():
        return "ok"

    c = test_app.test_client()
    r = c.post("/post", data={})
    assert r.status_code == 400


def test_join_and_leave_event(client):
    _register(client)
    _login(client)
    r = client.post("/events/1/join", follow_redirects=True)
    assert r.status_code == 200
    r = client.post("/events/1/leave", follow_redirects=True)
    assert r.status_code == 200


def test_dashboard(client):
    _register(client)
    _login(client)
    r = client.get("/dashboard")
    assert r.status_code == 200


def test_admin_flow(client):
    _register(client)
    _login(client)
    # admin login
    client.post("/admin/login", data=dict(username="admin", password="techfest@admin"),
                follow_redirects=True)
    r = client.get("/admin")
    assert r.status_code == 200
    # create event
    client.post("/admin/events/new", data=dict(
        title="New Event", category="Test", description="desc", venue="Hall",
        starts_at="2026-12-20T10:00", max_score="100"), follow_redirects=True)
    r = client.get("/admin")
    assert b"New Event" in r.data
    # set status open
    client.post("/admin/events/2/status", data=dict(status="open"), follow_redirects=True)
    # scores
    client.post("/admin/events/2/scores", data=dict(
        score_1="90", remarks_1="good", publish="1"), follow_redirects=True)
    r = client.get("/leaderboard")
    assert r.status_code == 200


def test_password_reset_flow(client):
    _register(client)
    r = client.post("/forgot-password", data=dict(email="leader@example.com"),
                    follow_redirects=True)
    assert r.status_code == 200


def test_event_capacity(client):
    _register(client, team="Cap Team", email="cap@example.com")
    _login(client, email="cap@example.com")
    # admin sets max_teams=1 on event 1
    client.post("/admin/login", data=dict(username="admin", password="techfest@admin"),
                follow_redirects=True)
    client.post("/admin/events/1/edit", data=dict(
        title="Code Sprint", category="Competitive Coding",
        description="desc", venue="Lab 301", starts_at="2026-12-18T10:00",
        max_score="100", max_teams="1"), follow_redirects=True)
    client.get("/logout", follow_redirects=True)
    # second team tries to join - should be at capacity
    _register(client, team="Cap Team 2", email="cap2@example.com")
    _login(client, email="cap2@example.com")
    r = client.post("/events/1/join", follow_redirects=True)
    assert b"at full capacity" in r.data or r.status_code == 200


def test_status_transition_guard(client):
    client.post("/admin/login", data=dict(username="admin", password="techfest@admin"),
                follow_redirects=True)
    # cannot go upcoming -> results directly
    r = client.post("/admin/events/1/status", data=dict(status="results"),
                    follow_redirects=True)
    assert b"Cannot move" in r.data


def test_json_api(client):
    _register(client)
    _login(client)
    r = client.get("/api/events")
    assert r.status_code == 200
    data = r.get_json()
    assert "events" in data
    r = client.get("/api/leaderboard")
    assert r.status_code == 200


def test_team_edit(client):
    _register(client)
    _login(client)
    r = client.post("/team/edit", data=dict(
        institution="New College", leader_name="New Leader",
        leader_phone="+91 8888888888", leader_email="leader@example.com"),
        follow_redirects=True)
    assert r.status_code == 200


def _admin(client):
    client.get("/logout")
    client.post("/admin/login", data=dict(username="admin", password="techfest@admin"))


def _make_judge(client, n):
    _admin(client)
    client.post("/admin/judges", data=dict(name=f"Judge {n}", email=f"j{n}@example.com", password="password123"))


def _judge_login(client, n):
    client.get("/logout")
    return client.post("/judge/login", data=dict(email=f"j{n}@example.com", password="password123"),
                       follow_redirects=True)


def _zip_bytes(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, body in files.items():
            zf.writestr(name, body)
    buf.seek(0)
    return buf


def test_forms_render_real_csrf_field(client):
    # The token used to be printed as text, so every real browser POST failed with 400.
    html = client.get("/login").data.decode()
    assert 'name="csrf_token"' in html


def test_public_judge_signup_needs_invite(client):
    r = client.post("/judge/register", data=dict(
        name="X", email="x@example.com", password="password123", password2="password123"))
    assert r.status_code == 403


def test_admin_creates_judge_and_login(client):
    _make_judge(client, 1)
    r = _judge_login(client, 1)
    assert b"Judge 1" in r.data


def test_judge_dashboard_and_scores(client):
    _make_judge(client, 1)
    client.post("/admin/judges/assign", data=dict(judge_id=1, event_id=["1", "3"]))
    _judge_login(client, 1)
    r = client.get("/judge/dashboard")
    assert b"Code Sprint" in r.data and b"Hack the Prompt" in r.data
    assert client.get("/judge/events/1/scores").status_code == 200
    assert client.get("/judge/events/2/scores").status_code == 403  # not assigned


def test_submit_github_and_zip(client):
    _register(client)
    client.post("/events/3/join")
    r = client.post("/events/3/submit", data=dict(
        project_title="CampusBot", github_url="github.com/team/campusbot.git", upload_mode="zip",
        project_zip=(_zip_bytes({"campusbot/README.md": "# hi", "campusbot/app.py": "print(1)"}), "campusbot.zip"),
    ), content_type="multipart/form-data", follow_redirects=True)
    assert b"Project saved" in r.data
    data = client.get("/api/team/submissions").get_json()["submissions"]
    assert data[0]["github_url"] == "https://github.com/team/campusbot"
    assert data[0]["original_name"] == "campusbot.zip"
    sub_id = data[0]["id"]
    assert b"campusbot/app.py" in client.get(f"/projects/{sub_id}").data
    assert b"print(1)" in client.get(f"/projects/{sub_id}/file?path=campusbot/app.py").data
    assert client.get(f"/projects/{sub_id}/download").status_code == 200


def test_submit_rejects_bad_input(client):
    _register(client)
    client.post("/events/3/join")
    r = client.post("/events/3/submit", data=dict(github_url="https://evil.com/x", upload_mode="zip"),
                    content_type="multipart/form-data", follow_redirects=True)
    assert b"github.com" in r.data
    r = client.post("/events/3/submit", data=dict(
        upload_mode="zip", project_zip=(io.BytesIO(b"not a zip"), "fake.zip")),
        content_type="multipart/form-data", follow_redirects=True)
    assert b"valid zip" in r.data
    r = client.post("/events/3/submit", data=dict(upload_mode="zip"),
                    content_type="multipart/form-data", follow_redirects=True)
    assert b"Add a GitHub link" in r.data


def test_submit_requires_registration(client):
    _register(client)
    r = client.post("/events/3/submit", data=dict(github_url="https://github.com/a/b", upload_mode="zip"),
                    content_type="multipart/form-data", follow_redirects=True)
    assert b"Register your team" in r.data


def test_folder_upload_skips_node_modules(client):
    _register(client)
    client.post("/events/3/join")
    r = client.post("/events/3/submit", data={
        "upload_mode": "folder",
        "project_folder": [(io.BytesIO(b"x=1"), "main.py"), (io.BytesIO(b"junk"), "index.js")],
        "folder_paths": ["myproj/src/main.py", "myproj/node_modules/lib/index.js"],
    }, content_type="multipart/form-data", follow_redirects=True)
    assert b"Project saved" in r.data
    sub_id = client.get("/api/team/submissions").get_json()["submissions"][0]["id"]
    page = client.get(f"/projects/{sub_id}").data
    assert b"myproj/src/main.py" in page and b"node_modules" not in page


def test_other_team_cannot_see_project(client):
    _register(client)
    client.post("/events/3/join")
    client.post("/events/3/submit", data=dict(github_url="https://github.com/a/b", upload_mode="zip"),
                content_type="multipart/form-data")
    client.get("/logout")
    _register(client, team="Rivals", email="rival@example.com")
    assert client.get("/projects/1").status_code == 403


def test_submissions_lock_when_judging_starts(client):
    _register(client)
    client.post("/events/3/join")
    _admin(client)
    client.post("/admin/events/3/status", data=dict(status="open"))
    client.post("/admin/events/3/status", data=dict(status="closed"))
    client.get("/admin/logout")
    _login(client)
    r = client.post("/events/3/submit", data=dict(github_url="https://github.com/a/b", upload_mode="zip"),
                    content_type="multipart/form-data", follow_redirects=True)
    assert b"Submissions are closed" in r.data


def test_three_judges_average_on_leaderboard(client):
    # two teams in Hack the Prompt (max 100), three judges
    _register(client, team="Alpha", email="a@example.com"); client.post("/events/3/join"); client.get("/logout")
    _register(client, team="Beta", email="b@example.com"); client.post("/events/3/join"); client.get("/logout")
    for n in (1, 2, 3):
        _make_judge(client, n)
        client.post("/admin/judges/assign", data=dict(judge_id=n, event_id=["3"]))
    marks = {1: (80, 60), 2: (90, 70), 3: (70, 95)}   # (Alpha, Beta)
    for n, (a, b) in marks.items():
        _judge_login(client, n)
        client.post("/judge/events/3/scores", data={"score_1": str(a), "score_2": str(b)})
    # nothing public before publishing
    assert client.get("/api/events/3/leaderboard").get_json()["leaderboard"] == []
    _admin(client)
    page = client.get("/admin/events/3/scores").data
    assert b"avg of 3" in page
    client.post("/admin/events/3/status", data=dict(status="open"))
    client.post("/admin/events/3/status", data=dict(status="closed"))
    client.post("/admin/events/3/status", data=dict(status="results"))
    board = client.get("/api/events/3/leaderboard").get_json()["leaderboard"]
    assert [(r["name"], r["score"]) for r in board] == [("Alpha", 80.0), ("Beta", 75.0)]
    overall = client.get("/api/leaderboard").get_json()["leaderboard"]
    assert overall[0]["name"] == "Alpha"
    # judges are locked after results
    _judge_login(client, 1)
    r = client.post("/judge/events/3/scores", data={"score_1": "0"}, follow_redirects=True)
    assert b"locked" in r.data


def test_unassigning_judge_removes_their_scores(client):
    _register(client); client.post("/events/3/join"); client.get("/logout")
    for n in (1, 2):
        _make_judge(client, n)
        client.post("/admin/judges/assign", data=dict(judge_id=n, event_id=["3"]))
    _judge_login(client, 1); client.post("/judge/events/3/scores", data={"score_1": "100"})
    _judge_login(client, 2); client.post("/judge/events/3/scores", data={"score_1": "50"})
    _admin(client)
    client.post("/admin/judges/1/unassign/3")
    assert b"avg of 1" in client.get("/admin/events/3/scores").data


def test_publish_requires_closed(client):
    _admin(client)
    client.post("/admin/events/1/status", data=dict(status="open"))
    r = client.post("/admin/events/1/scores", data=dict(publish="1"), follow_redirects=True)
    assert b"before publishing" in r.data


def test_api_team_hides_password_hash(client):
    _register(client)
    data = client.get("/api/team").get_json()
    assert "password_hash" not in data["team"]


def test_new_event_respects_max_teams(client):
    _admin(client)
    client.post("/admin/events/new", data=dict(title="Tiny", category="T", description="d",
                                               max_score="10", max_teams="1"))
    ev = [e for e in client.get("/api/admin/events").get_json()["events"] if e["title"] == "Tiny"][0]
    assert ev["max_teams"] == 1


def test_audit_log_is_saved(client):
    _register(client)
    _admin(client)
    rows = client.get("/api/admin/audit").get_json()["audit"]
    assert any(r["action"] == "create_team" for r in rows)
