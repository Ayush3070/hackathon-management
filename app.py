"""
HACKFEST '26 — team registration, events and leaderboards for a college techfest.
Run:  pip install -r requirements.txt  &&  flask --app app run  ->  http://localhost:8000
Admin: http://localhost:8000/admin
"""
import os
import logging
from logging.handlers import RotatingFileHandler
from flask import Flask, g, redirect, session, url_for
from flask_wtf.csrf import CSRFProtect

from models import init_db, close_db, DB_PATH, STATUSES
from auth import init_limiter

csrf = CSRFProtect()


def create_app():
    app = Flask(__name__)

    # ---------------- config ----------------
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY")
    if not app.config["SECRET_KEY"]:
        raise RuntimeError("SECRET_KEY environment variable is required")
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SECURE"] = os.environ.get("SESSION_COOKIE_SECURE", "true").lower() == "true"
    app.config["SESSION_COOKIE_SAMESITE"] = os.environ.get("SESSION_COOKIE_SAMESITE", "Lax")
    app.config["PERMANENT_SESSION_LIFETIME"] = int(os.environ.get("SESSION_LIFETIME_SECONDS", "1209600"))  # 14 days

    admin_pass = os.environ.get("ADMIN_PASS", "techfest@admin")
    app.config["ADMIN_USER"] = os.environ.get("ADMIN_USER", "admin")
    from werkzeug.security import generate_password_hash
    app.config["ADMIN_PASSWORD_HASH"] = generate_password_hash(admin_pass)

    global DB_PATH
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    DB_PATH = os.environ.get("TECHFEST_DB", os.path.join(BASE_DIR, "techfest.db"))
    app.config["DB_PATH"] = DB_PATH
    import models
    models.DB_PATH = DB_PATH

    FEST_NAME = os.environ.get("FEST_NAME", "HACKFEST '26")
    FEST_TAGLINE = os.environ.get("FEST_TAGLINE", "Build. Break. Ship. — 36 hours of code, circuits and chaos.")
    TEAM_PREFIX = os.environ.get("TEAM_PREFIX", "HF26")
    MIN_MEMBERS = int(os.environ.get("MIN_MEMBERS", "2"))
    MAX_MEMBERS = int(os.environ.get("MAX_MEMBERS", "6"))

    app.config.update(
        FEST_NAME=FEST_NAME,
        FEST_TAGLINE=FEST_TAGLINE,
        TEAM_PREFIX=TEAM_PREFIX,
        MIN_MEMBERS=MIN_MEMBERS,
        MAX_MEMBERS=MAX_MEMBERS,
    )

    # ---------------- logging ----------------
    if not app.debug and not app.testing:
        log_dir = os.path.join(BASE_DIR, "logs")
        os.makedirs(log_dir, exist_ok=True)
        file_handler = RotatingFileHandler(
            os.path.join(log_dir, "techfest.log"), maxBytes=1_000_000, backupCount=3)
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s: %(message)s [in %(pathname)s:%(lineno)d]"))
        app.logger.addHandler(file_handler)
        app.logger.setLevel(logging.INFO)
        app.logger.info("HACKFEST startup")


    # ---------------- extensions ----------------
    csrf.init_app(app)
    init_limiter(app)

    # ---------------- teardown ----------------
    app.teardown_appcontext(close_db)

    # ---------------- blueprints ----------------
    from web import web_bp
    from api import api_bp
    app.register_blueprint(web_bp)
    app.register_blueprint(api_bp, url_prefix="/api")

    # ---------------- context processors / filters ----------------
    @app.context_processor
    def inject_globals():
        from models import get_db, team_code
        db = get_db()
        tid = session.get("team_id")
        me = db.execute("SELECT * FROM teams WHERE id=?", (tid,)).fetchone() if tid else None
        jid = session.get("judge_id")
        judge = db.execute("SELECT * FROM judges WHERE id=?", (jid,)).fetchone() if jid else None
        return dict(
            FEST_NAME=app.config["FEST_NAME"],
            FEST_TAGLINE=app.config["FEST_TAGLINE"],
            STATUSES=STATUSES,
            me=me,
            judge=judge,
            is_admin=session.get("is_admin", False),
            team_code=lambda tid: team_code(tid, app.config["TEAM_PREFIX"]),
            MIN_MEMBERS=app.config["MIN_MEMBERS"],
            MAX_MEMBERS=app.config["MAX_MEMBERS"],
        )

    @app.template_filter("when")
    def fmt_when(value):
        if not value:
            return "TBA"
        try:
            from datetime import datetime
            return datetime.fromisoformat(value).strftime("%d %b · %I:%M %p")
        except ValueError:
            return value

    # ---------------- init db ----------------
    with app.app_context():
        init_db()

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "false").lower() == "true",
            port=int(os.environ.get("PORT", 8000)))
