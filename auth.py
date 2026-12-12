"""
Authentication helpers, CSRF, rate limiting and session security.
"""
import re
import os
from functools import wraps

from flask import session, request, flash, redirect, url_for, current_app
from werkzeug.security import check_password_hash, generate_password_hash
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^\+?\d[\d\s-]{8,14}$")


# Only the login / sign-up forms are rate limited. The old global "50 per hour"
# default meant a whole college sharing one Wi-Fi IP got locked out within minutes.
limiter = Limiter(key_func=get_remote_address, default_limits=[])
LOGIN_LIMIT = "10 per minute"


def init_limiter(app):
    app.config.setdefault("RATELIMIT_STORAGE_URI", os.environ.get("RATELIMIT_STORAGE_URL", "memory://"))
    limiter.init_app(app)
    return limiter


def current_team(db=None):
    from flask import g, session
    from models import get_db
    if db is None:
        db = get_db()
    tid = session.get("team_id")
    if not tid:
        return None
    return db.execute("SELECT * FROM teams WHERE id=?", (tid,)).fetchone()


def team_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if not current_team():
            flash("Log in as a team leader first.", "warn")
            return redirect(url_for("web.login", next=request.path))
        return view(*a, **kw)
    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if not session.get("is_admin"):
            return redirect(url_for("web.admin_login"))
        return view(*a, **kw)
    return wrapped


def verify_admin(password):
    admin_hash = current_app.config.get("ADMIN_PASSWORD_HASH")
    admin_user = current_app.config.get("ADMIN_USER", "admin")
    if request.form.get("username") != admin_user:
        return False
    if not admin_hash:
        return False
    return check_password_hash(admin_hash, password)


def is_safe_url(target):
    from urllib.parse import urlparse, urljoin
    ref_url = urlparse(request.host_url)
    test_url = urlparse(urljoin(request.host_url, target))
    return test_url.scheme in ("http", "https") and ref_url.netloc == test_url.netloc


# ---------------- judges ----------------
def current_judge(db=None):
    from flask import g, session
    from models import get_db
    if db is None:
        db = get_db()
    jid = session.get("judge_id")
    if not jid:
        return None
    return db.execute("SELECT * FROM judges WHERE id=?", (jid,)).fetchone()


def judge_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if not current_judge():
            flash("Log in as a judge first.", "warn")
            return redirect(url_for("web.judge_login", next=request.path))
        return view(*a, **kw)
    return wrapped


def is_assigned(db, judge_id, event_id):
    return bool(db.execute("SELECT 1 FROM judge_event_assignments WHERE judge_id=? AND event_id=?",
                           (judge_id, event_id)).fetchone())


def assigned_events(db, judge_id):
    return db.execute(
        """SELECT e.* FROM judge_event_assignments j
           JOIN events e ON e.id=j.event_id
           WHERE j.judge_id=? ORDER BY e.starts_at""", (judge_id,)).fetchall()
