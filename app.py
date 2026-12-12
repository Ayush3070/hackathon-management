"""
HACKFEST '26 — team registration, events and leaderboards for a college techfest.
Run:  pip install -r requirements.txt  &&  flask --app app run  ->  http://localhost:8000
Admin: http://localhost:8000/admin

Backends (v1.4): with DATABASE_URL set the app uses Postgres (Neon recommended, see
NEON_SETUP.md); with S3_BUCKET + S3_ACCESS_KEY_ID + S3_SECRET_ACCESS_KEY set, project zips
go to a private S3-compatible bucket (Cloudflare R2, AWS S3...); SUPABASE_* still works for
Supabase Storage. Without them it runs on SQLite + local uploads, exactly as before.
SMTP_* turns on real password-reset emails. See .env.example.
"""
import os
import logging

from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# Load .env (never overrides variables already set in the real environment).
# The test suite sets HACKFEST_SKIP_DOTENV=1 so a developer's .env can't point tests at Supabase.
if os.environ.get("HACKFEST_SKIP_DOTENV") != "1":
    load_dotenv(os.path.join(BASE_DIR, ".env"))

from logging.handlers import RotatingFileHandler
from flask import Flask, flash, g, redirect, render_template, request, session, url_for
from flask_wtf.csrf import CSRFProtect, CSRFError

from models import init_db, DB_PATH, STATUSES
from db import close_db, engine as db_engine, database_url, redact_url
import storage
from auth import init_limiter

csrf = CSRFProtect()


def create_app():
    app = Flask(__name__)

    # Behind a hosting proxy (Render, Railway, Koyeb, Nginx...) trust its X-Forwarded-* headers,
    # so rate limits see each visitor's real IP (not the proxy's) and links use https.
    if os.environ.get("TRUST_PROXY", "false").lower() == "true":
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    # ---------------- config ----------------
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY")
    if not app.config["SECRET_KEY"]:
        raise RuntimeError("SECRET_KEY environment variable is required")
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    # Secure cookies are only sent over HTTPS. Defaulting this to true broke login on
    # plain http://localhost in Safari, so it is now opt-in: set SESSION_COOKIE_SECURE=true in production.
    app.config["SESSION_COOKIE_SECURE"] = os.environ.get("SESSION_COOKIE_SECURE", "false").lower() == "true"
    app.config["SESSION_COOKIE_SAMESITE"] = os.environ.get("SESSION_COOKIE_SAMESITE", "Lax")
    app.config["PERMANENT_SESSION_LIFETIME"] = int(os.environ.get("SESSION_LIFETIME_SECONDS", "1209600"))  # 14 days

    admin_pass = os.environ.get("ADMIN_PASS", "techfest@admin")
    app.config["ADMIN_USER"] = os.environ.get("ADMIN_USER", "admin")
    from werkzeug.security import generate_password_hash
    app.config["ADMIN_PASSWORD_HASH"] = generate_password_hash(admin_pass)

    global DB_PATH
    DB_PATH = os.environ.get("TECHFEST_DB", os.path.join(BASE_DIR, "techfest.db"))
    app.config["DB_PATH"] = DB_PATH
    import models
    models.DB_PATH = DB_PATH

    FEST_NAME = os.environ.get("FEST_NAME", "HACKFEST '26")
    FEST_TAGLINE = os.environ.get("FEST_TAGLINE", "Build. Break. Ship. — 36 hours of code, circuits and chaos.")
    TEAM_PREFIX = os.environ.get("TEAM_PREFIX", "HF26")
    MIN_MEMBERS = int(os.environ.get("MIN_MEMBERS", "2"))
    MAX_MEMBERS = int(os.environ.get("MAX_MEMBERS", "6"))

    # ---- project submissions ----
    app.config["UPLOAD_DIR"] = os.environ.get("UPLOAD_DIR", os.path.join(BASE_DIR, "uploads"))
    app.config["MAX_UPLOAD_MB"] = int(os.environ.get("MAX_UPLOAD_MB", "50"))
    app.config["MAX_CONTENT_LENGTH"] = app.config["MAX_UPLOAD_MB"] * 1024 * 1024

    # ---- backends ----
    # Credentials (DATABASE_URL, SUPABASE_SERVICE_KEY) are deliberately NOT copied into
    # app.config: Jinja exposes `config` to every template. Only the engine names go there.
    app.config["DB_ENGINE"] = db_engine()
    app.extensions["storage"] = storage.from_env(app.config["UPLOAD_DIR"])
    app.config["STORAGE_BACKEND"] = app.extensions["storage"].kind
    if not app.extensions["storage"].remote:
        os.makedirs(app.config["UPLOAD_DIR"], exist_ok=True)
    app.config["SIGNED_URL_TTL"] = int(os.environ.get("SIGNED_URL_TTL", "60"))

    # Judges are created by the admin. Public self sign-up only works with this code.
    app.config["JUDGE_INVITE_CODE"] = os.environ.get("JUDGE_INVITE_CODE", "")
    # Password-reset links go by email when SMTP_* is set (mailer.py). Without mail, the dev
    # convenience of showing the link on screen stays on unless SHOW_RESET_TOKEN=false.
    import mailer
    app.config["MAIL_ENABLED"] = mailer.enabled()
    app.config["SHOW_RESET_TOKEN"] = os.environ.get(
        "SHOW_RESET_TOKEN", "false" if app.config["MAIL_ENABLED"] else "true").lower() == "true"
    app.config["PUBLIC_BASE_URL"] = (os.environ.get("PUBLIC_BASE_URL") or "").strip().rstrip("/") or None
    app.config["RATELIMIT_ENABLED"] = os.environ.get("RATELIMIT_ENABLED", "true").lower() == "true"

    app.config.update(
        FEST_NAME=FEST_NAME,
        FEST_TAGLINE=FEST_TAGLINE,
        TEAM_PREFIX=TEAM_PREFIX,
        MIN_MEMBERS=MIN_MEMBERS,
        MAX_MEMBERS=MAX_MEMBERS,
    )

    # ---------------- logging ----------------
    if not app.debug and not app.testing and not any(
            isinstance(h, RotatingFileHandler) for h in app.logger.handlers):
        log_dir = os.path.join(BASE_DIR, "logs")
        os.makedirs(log_dir, exist_ok=True)
        file_handler = RotatingFileHandler(
            os.path.join(log_dir, "techfest.log"), maxBytes=1_000_000, backupCount=3)
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s: %(message)s [in %(pathname)s:%(lineno)d]"))
        app.logger.addHandler(file_handler)
        app.logger.setLevel(logging.INFO)
        app.logger.info("HACKFEST startup (db=%s%s, storage=%s, mail=%s)", app.config["DB_ENGINE"],
                        f" {redact_url(database_url())}" if database_url() else "",
                        app.config["STORAGE_BACKEND"], "smtp" if app.config["MAIL_ENABLED"] else "off")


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

    @app.template_filter("size")
    def fmt_size(value):
        from projects import human_size
        return human_size(value)

    # ---------------- errors ----------------
    @app.errorhandler(404)
    def not_found(_e):
        return render_template("404.html", code=404, title="Nothing at this address",
                               msg="The page moved, or never existed."), 404

    @app.errorhandler(403)
    def forbidden(_e):
        return render_template("404.html", code=403, title="Not allowed",
                               msg="You don't have access to this page."), 403

    @app.errorhandler(413)
    def too_large(_e):
        flash(f"That upload is too big. The limit is {app.config['MAX_UPLOAD_MB']} MB. "
              "Leave out node_modules, venv and datasets, or submit a GitHub link instead.", "error")
        return redirect(request.referrer or url_for("web.dashboard"))

    @app.errorhandler(CSRFError)
    def csrf_error(_e):
        flash("Your form expired. Please try again.", "warn")
        return redirect(request.referrer or url_for("web.index"))

    @app.errorhandler(429)
    def rate_limited(_e):
        flash("Too many attempts. Wait a minute and try again.", "error")
        return redirect(request.referrer or url_for("web.index"))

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
