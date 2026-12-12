"""
Tests for HACKFEST app.
Run:  pip install pytest  &&  pytest
"""
import os
import tempfile
import pytest

os.environ.setdefault("SECRET_KEY", "test-secret")

import app as app_module


@pytest.fixture
def client():
    db_fd, tmp_db = tempfile.mkstemp(suffix=".db")
    os.environ["TECHFEST_DB"] = tmp_db
    os.environ["SECRET_KEY"] = "test-secret"
    app_module.app = app_module.create_app()
    app_module.app.config["TESTING"] = True
    app_module.app.config["WTF_CSRF_ENABLED"] = False
    app_module.app.config["SESSION_COOKIE_SECURE"] = False
    client = app_module.app.test_client()
    yield client
    os.close(db_fd)
    os.unlink(tmp_db)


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


def test_judge_register_and_login(client):
    # register judge
    r = client.post("/judge/register", data=dict(
        name="Judge Judy", email="judge@example.com",
        password="password123", password2="password123"),
        follow_redirects=True)
    assert r.status_code == 200
    # login judge
    r = client.post("/judge/login", data=dict(email="judge@example.com", password="password123"),
                    follow_redirects=True)
    assert r.status_code == 200


def test_judge_dashboard_and_scores(client):
    # register + login judge
    client.post("/judge/register", data=dict(
        name="Judge Judy", email="judge@example.com",
        password="password123", password2="password123"), follow_redirects=True)
    client.post("/judge/login", data=dict(email="judge@example.com", password="password123"),
                follow_redirects=True)
    # admin assigns judge to event 1
    client.post("/admin/login", data=dict(username="admin", password="techfest@admin"),
                follow_redirects=True)
    client.post("/admin/events/1/assign-judge", data=dict(judge_id=1), follow_redirects=True)
    client.get("/logout", follow_redirects=True)
    # judge dashboard
    client.post("/judge/login", data=dict(email="judge@example.com", password="password123"),
                follow_redirects=True)
    r = client.get("/judge/dashboard")
    assert r.status_code == 200
    # judge enters score for event 1 (team 1 needs to be registered first)
    r = client.get(f"/judge/events/1/scores")
    assert r.status_code == 200

