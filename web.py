"""
HTML routes (server-rendered pages).
"""
from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template, request,
                   send_file, session, url_for)
from datetime import datetime, timedelta
from werkzeug.security import check_password_hash, generate_password_hash
from itsdangerous import URLSafeTimedSerializer, SignatureExpired, BadSignature

from models import (get_db, init_db, now_iso, team_code, event_leaderboard,
                    overall_leaderboard, audit, compute_final_scores, judge_progress,
                    STATUSES, VALID_TRANSITIONS, SEED_EVENTS)
from auth import (current_team, team_required, admin_required, is_safe_url,
                  current_judge, judge_required, assigned_events, is_assigned,
                  limiter, LOGIN_LIMIT)
import projects
import storage
import mailer
from projects import SubmissionError

web_bp = Blueprint("web", __name__)

EMAIL_RE = __import__("re").compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = __import__("re").compile(r"^\+?\d[\d\s-]{8,14}$")


def paginate(query, args=(), page=1, per_page=25):
    db = get_db()
    count = db.execute(f"SELECT COUNT(*) FROM ({query}) AS sub", args).fetchone()[0]
    offset = (page - 1) * per_page
    rows = db.execute(f"{query} LIMIT ? OFFSET ?", args + (per_page, offset)).fetchall()
    total_pages = (count + per_page - 1) // per_page
    return rows, page, total_pages, count


# ----------------------------------------------------------------- public pages
@web_bp.route("/")
def index():
    db = get_db()
    stats = dict(
        teams=db.execute("SELECT COUNT(*) FROM teams").fetchone()[0],
        hackers=db.execute("SELECT COUNT(*) FROM members").fetchone()[0]
        + db.execute("SELECT COUNT(*) FROM teams").fetchone()[0],
        events=db.execute("SELECT COUNT(*) FROM events").fetchone()[0],
        live=db.execute("SELECT COUNT(*) FROM events WHERE status='open'").fetchone()[0],
    )
    events = db.execute("SELECT * FROM events ORDER BY starts_at LIMIT 4").fetchall()
    return render_template("index.html", stats=stats, events=events)


@web_bp.route("/events")
def events():
    cat = request.args.get("category")
    page = request.args.get("page", 1, type=int)
    db = get_db()
    q = "SELECT e.*, (SELECT COUNT(*) FROM registrations r WHERE r.event_id=e.id) AS teams FROM events e"
    args = ()
    if cat:
        q += " WHERE category=?"
        args = (cat,)
    rows, page, total_pages, count = paginate(q + " ORDER BY starts_at", args, page)
    cats = [r[0] for r in db.execute("SELECT DISTINCT category FROM events ORDER BY category")]
    registered = set()
    me = current_team(db)
    if me:
        registered = {r[0] for r in db.execute(
            "SELECT event_id FROM registrations WHERE team_id=?", (me["id"],))}
    return render_template("events.html", events=rows, cats=cats, active_cat=cat,
                           registered=registered, page=page, total_pages=total_pages)


@web_bp.route("/events/<int:event_id>")
def event_detail(event_id):
    db = get_db()
    ev = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone() or abort(404)
    count = db.execute("SELECT COUNT(*) FROM registrations WHERE event_id=?", (event_id,)).fetchone()[0]
    me = current_team(db)
    is_registered = bool(me and db.execute(
        "SELECT 1 FROM registrations WHERE team_id=? AND event_id=?", (me["id"], event_id)).fetchone())
    board = event_leaderboard(db, event_id) if ev["status"] == "results" else []
    return render_template("event.html", ev=ev, count=count, is_registered=is_registered, board=board)


@web_bp.route("/events/<int:event_id>/join", methods=["POST"])
@team_required
def join_event(event_id):
    db = get_db()
    me = current_team(db)
    ev = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone() or abort(404)
    full = ev["max_teams"] is not None and db.execute(
        "SELECT COUNT(*) FROM registrations WHERE event_id=?", (event_id,)).fetchone()[0] >= ev["max_teams"]
    if ev["status"] not in ("upcoming", "open"):
        flash("Registrations for this event are closed.", "error")
    elif full:
        flash("This event is at full capacity.", "error")
    else:
        try:
            db.execute("INSERT INTO registrations (team_id, event_id, created_at) VALUES (?,?,?)",
                       (me["id"], event_id, now_iso()))
            db.commit()
            audit(db, me["leader_email"], "register_event", "event", event_id,
                  f"team {me['name']} joined {ev['title']}")
            flash(f"You're in for {ev['title']}.", "ok")
        except Exception:
            db.rollback()
            flash("Your team is already registered for this event.", "warn")
    return redirect(request.referrer or url_for("web.event_detail", event_id=event_id))


@web_bp.route("/events/<int:event_id>/leave", methods=["POST"])
@team_required
def leave_event(event_id):
    db = get_db()
    me = current_team(db)
    ev = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone() or abort(404)
    if ev["status"] != "upcoming":
        flash("You can only withdraw before the event goes live.", "error")
    else:
        sub = db.execute("SELECT file_name FROM submissions WHERE team_id=? AND event_id=?",
                         (me["id"], event_id)).fetchone()
        db.execute("DELETE FROM registrations WHERE team_id=? AND event_id=?", (me["id"], event_id))
        db.execute("DELETE FROM submissions WHERE team_id=? AND event_id=?", (me["id"], event_id))
        db.commit()
        if sub and sub["file_name"]:
            projects.delete_file(sub["file_name"])
        audit(db, me["leader_email"], "leave_event", "event", event_id,
             f"team {me['name']} withdrew from {ev['title']}")
        flash(f"Withdrawn from {ev['title']}.", "ok")
    return redirect(request.referrer or url_for("web.events"))


@web_bp.route("/leaderboard")
def leaderboard():
    db = get_db()
    per_page = 25
    page = max(1, request.args.get("page", 1, type=int))
    published = db.execute("SELECT * FROM events WHERE status='results' ORDER BY starts_at").fetchall()
    boards = [(e, event_leaderboard(db, e["id"])[:5]) for e in published]
    # Rank across the whole board first, then slice — the old version re-ranked each
    # page from #1 and showed page 2's top teams on the podium.
    full = overall_leaderboard(db)
    total_pages = max(1, (len(full) + per_page - 1) // per_page)
    page = min(page, total_pages)
    ranked = full[(page - 1) * per_page: page * per_page]
    return render_template("leaderboard.html", overall=ranked, boards=boards,
                           page=page, total_pages=total_pages, show_podium=(page == 1))


# ----------------------------------------------------------------- team auth
@web_bp.route("/register", methods=["GET", "POST"])
@limiter.limit(LOGIN_LIMIT, methods=["POST"])
def register():
    db = get_db()
    if current_team(db):
        return redirect(url_for("web.dashboard"))
    form = request.form
    errors = []
    if request.method == "POST":
        team = form.get("team_name", "").strip()
        inst = form.get("institution", "").strip()
        lname = form.get("leader_name", "").strip()
        lemail = form.get("leader_email", "").strip().lower()
        lphone = form.get("leader_phone", "").strip()
        pw = form.get("password", "")
        pw2 = form.get("password2", "")
        names = form.getlist("m_name")
        emails = form.getlist("m_email")
        phones = form.getlist("m_phone")
        years = form.getlist("m_year")
        members = [(n.strip(), e.strip().lower(), p.strip(), y.strip())
                   for n, e, p, y in zip(names, emails, phones, years) if n.strip()]

        if len(team) < 3:
            errors.append("Team name needs at least 3 characters.")
        if not inst:
            errors.append("Institution is required.")
        if not lname:
            errors.append("Leader name is required.")
        if not EMAIL_RE.match(lemail):
            errors.append("Leader email looks invalid.")
        if not PHONE_RE.match(lphone):
            errors.append("Leader phone looks invalid.")
        if len(pw) < 8:
            errors.append("Password must be at least 8 characters.")
        if pw != pw2:
            errors.append("Passwords don't match.")
        total = len(members) + 1
        from flask import current_app
        mn = current_app.config["MIN_MEMBERS"]
        mx = current_app.config["MAX_MEMBERS"]
        if not (mn <= total <= mx):
            errors.append(f"Teams need {mn}–{mx} people including the leader (you have {total}).")
        for n, e, p, y in members:
            if e and not EMAIL_RE.match(e):
                errors.append(f"Email for {n} looks invalid.")
        all_emails = [lemail] + [m[1] for m in members if m[1]]
        if len(all_emails) != len(set(all_emails)):
            errors.append("Each member needs a different email.")

        if not errors:
            if db.execute("SELECT 1 FROM teams WHERE lower(name)=lower(?)", (team,)).fetchone():
                errors.append("That team name is taken.")
            if db.execute("SELECT 1 FROM teams WHERE lower(leader_email)=lower(?)", (lemail,)).fetchone():
                errors.append("A team is already registered with this leader email.")

        if not errors:
            try:
                tid = db.insert(
                    "INSERT INTO teams (name, institution, leader_name, leader_email, leader_phone, password_hash, created_at)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (team, inst, lname, lemail, lphone, generate_password_hash(pw), now_iso()))
                db.executemany("INSERT INTO members (team_id, name, email, phone, year) VALUES (?,?,?,?,?)",
                               [(tid,) + m for m in members])
                db.commit()
                audit(db, lemail, "create_team", "team", tid, f"team '{team}' registered")
                session.clear()
                session["team_id"] = tid
                flash(f"Team registered. Your Team ID is {team_code(tid)} — keep it handy.", "ok")
                return redirect(url_for("web.dashboard"))
            except Exception:
                db.rollback()
                errors.append("Registration failed. Please try again.")
    return render_template("register.html", errors=errors, form=form)


@web_bp.route("/login", methods=["GET", "POST"])
@limiter.limit(LOGIN_LIMIT, methods=["POST"])
def login():
    db = get_db()
    if current_team(db):
        return redirect(url_for("web.dashboard"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        team = db.execute("SELECT * FROM teams WHERE lower(leader_email)=lower(?)", (email,)).fetchone()
        if team and check_password_hash(team["password_hash"], pw):
            session.clear()
            session["team_id"] = team["id"]
            session.permanent = True
            nxt = request.args.get("next", "")
            if not nxt or not is_safe_url(nxt):  # empty `next` used to send an empty Location header
                nxt = url_for("web.dashboard")
            audit(db, email, "login", "team", team["id"], "team leader logged in")
            flash(f"Welcome back, {team['leader_name']}.", "ok")
            return redirect(nxt)
        flash("Wrong email or password.", "error")
    return render_template("login.html")


# ---- password reset ----
def _serializer():
    from flask import current_app
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="password-reset")


@web_bp.route("/forgot-password", methods=["GET", "POST"])
@limiter.limit(LOGIN_LIMIT, methods=["POST"])
def forgot_password():
    db = get_db()
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        team = db.execute("SELECT * FROM teams WHERE lower(leader_email)=lower(?)", (email,)).fetchone()
        if team:
            token = _serializer().dumps(team["id"])
            db.execute("DELETE FROM password_reset_tokens WHERE team_id=? AND used=0", (team["id"],))
            db.execute(
                "INSERT INTO password_reset_tokens (team_id, token, expires_at, used, created_at)"
                " VALUES (?,?,?,0,?)",
                (team["id"], token,
                 (datetime.now() + timedelta(hours=1)).isoformat(timespec="seconds"), now_iso()))
            db.commit()
            audit(db, email, "request_password_reset", "team", team["id"], "reset token issued")
            if mailer.enabled():
                base = current_app.config.get("PUBLIC_BASE_URL")
                link = (base + url_for("web.reset_password", token=token)) if base \
                    else url_for("web.reset_password", token=token, _external=True)
                fest = current_app.config["FEST_NAME"]
                try:
                    mailer.send(
                        team["leader_email"], f"{fest}: reset your password",
                        f"Hi {team['leader_name']},\n\nSomeone asked to reset the password for team "
                        f"'{team['name']}'. Open this link within 1 hour to choose a new one:\n\n{link}\n\n"
                        "If it wasn't you, ignore this email; your password stays the same.\n\n- " + fest)
                except Exception as e:  # never reveal delivery problems to the visitor
                    current_app.logger.error("reset email to team %s failed: %s", team["id"], e)
            elif current_app.config["SHOW_RESET_TOKEN"]:
                # Dev only: no mail server configured, so show the link on screen.
                return render_template("reset_show.html", token=token, team=team)
        flash("If that email is registered, a reset link has been sent.", "ok")
    return render_template("forgot.html")


@web_bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    db = get_db()
    try:
        team_id = _serializer().loads(token, max_age=3600)
    except (SignatureExpired, BadSignature):
        abort(404)
    row = db.execute("SELECT * FROM password_reset_tokens WHERE token=? AND used=0", (token,)).fetchone()
    team = db.execute("SELECT * FROM teams WHERE id=?", (team_id,)).fetchone()
    if not row or not team:
        abort(404)
    if request.method == "POST":
        pw = request.form.get("password", "")
        pw2 = request.form.get("password2", "")
        if len(pw) < 8:
            flash("Password must be at least 8 characters.", "error")
        elif pw != pw2:
            flash("Passwords don't match.", "error")
        else:
            db.execute("UPDATE teams SET password_hash=? WHERE id=?",
                       (generate_password_hash(pw), team_id))
            db.execute("UPDATE password_reset_tokens SET used=1 WHERE token=?", (token,))
            db.commit()
            audit(db, None, "complete_password_reset", "team", team_id, "password reset completed")
            flash("Password reset. You can log in now.", "ok")
            return redirect(url_for("web.login"))
    return render_template("reset.html", team=team)


@web_bp.route("/logout")
def logout():
    db = get_db()
    me = current_team(db)
    if me:
        audit(db, me["leader_email"], "logout", "team", me["id"], "team leader logged out")
    session.clear()
    return redirect(url_for("web.index"))


@web_bp.route("/dashboard")
@team_required
def dashboard():
    db = get_db()
    me = current_team(db)
    members = db.execute("SELECT * FROM members WHERE team_id=? ORDER BY id", (me["id"],)).fetchall()
    my_events = db.execute(
        """SELECT e.*, s.score, sub.id AS sub_id, sub.github_url, sub.original_name, sub.updated_at AS sub_updated
           FROM registrations r JOIN events e ON e.id=r.event_id
           LEFT JOIN scores s ON s.event_id=e.id AND s.team_id=r.team_id
           LEFT JOIN submissions sub ON sub.event_id=e.id AND sub.team_id=r.team_id
           WHERE r.team_id=? ORDER BY e.starts_at""", (me["id"],)).fetchall()
    ranks = {}
    for e in my_events:
        if e["status"] == "results":
            for row in event_leaderboard(db, e["id"]):
                if row["id"] == me["id"]:
                    ranks[e["id"]] = row["rank"]
    return render_template("dashboard.html", members=members, my_events=my_events, ranks=ranks)


# ----------------------------------------------------------------- project submissions
SUBMIT_OPEN = ("upcoming", "open")


def _registered(db, team_id, event_id):
    return bool(db.execute("SELECT 1 FROM registrations WHERE team_id=? AND event_id=?",
                           (team_id, event_id)).fetchone())


@web_bp.route("/events/<int:event_id>/submit", methods=["GET", "POST"])
@team_required
def submit_project(event_id):
    db = get_db()
    me = current_team(db)
    ev = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone() or abort(404)
    if not _registered(db, me["id"], event_id):
        flash("Register your team for this event before submitting a project.", "warn")
        return redirect(url_for("web.event_detail", event_id=event_id))
    sub = db.execute("SELECT * FROM submissions WHERE team_id=? AND event_id=?",
                     (me["id"], event_id)).fetchone()
    can_edit = ev["status"] in SUBMIT_OPEN
    errors = []
    if request.method == "POST":
        if not can_edit:
            flash("Submissions are closed for this event. Judging has started.", "error")
            return redirect(url_for("web.submit_project", event_id=event_id))
        f = request.form
        title = f.get("project_title", "").strip()[:120]
        notes = f.get("notes", "").strip()[:2000]
        mode = f.get("upload_mode", "zip")
        new_file = None
        try:
            github = projects.normalise_github(f.get("github_url", ""))
            if mode == "folder":
                folder_files = request.files.getlist("project_folder")
                if any(x.filename for x in folder_files):
                    new_file = projects.save_folder(folder_files, f.getlist("folder_paths"))
            else:
                z = request.files.get("project_zip")
                if z and z.filename:
                    new_file = projects.save_zip(z)
        except SubmissionError as e:
            errors.append(str(e))
            github = None
        remove_file = f.get("remove_file") == "1" and not new_file
        has_file = bool(new_file) or (sub and sub["file_name"] and not remove_file)
        if not errors and not github and not has_file:
            errors.append("Add a GitHub link, upload a zip, or upload your project folder.")
        if errors:
            if new_file:
                projects.delete_file(new_file[0])
        else:
            old_file = sub["file_name"] if sub else None
            if new_file:
                file_name, original, size = new_file
            elif sub and not remove_file:
                file_name, original, size = sub["file_name"], sub["original_name"], sub["file_size"]
            else:
                file_name = original = size = None
            db.execute(
                """INSERT INTO submissions (team_id, event_id, project_title, github_url, file_name,
                       original_name, file_size, notes, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(team_id, event_id) DO UPDATE SET project_title=excluded.project_title,
                       github_url=excluded.github_url, file_name=excluded.file_name,
                       original_name=excluded.original_name, file_size=excluded.file_size,
                       notes=excluded.notes, updated_at=excluded.updated_at""",
                (me["id"], event_id, title or None, github, file_name, original, size, notes or None,
                 now_iso(), now_iso()))
            db.commit()
            if old_file and old_file != file_name:
                projects.delete_file(old_file)
            audit(db, me["leader_email"], "submit_project", "event", event_id,
                  f"team {me['name']} {'updated' if sub else 'submitted'} project for {ev['title']}")
            flash("Project saved. Judges will see it once judging starts. You can update it until the event closes.", "ok")
            return redirect(url_for("web.dashboard"))
    return render_template("submit.html", ev=ev, sub=sub, can_edit=can_edit, errors=errors,
                           form=request.form if request.method == "POST" else {},
                           max_mb=current_app.config["MAX_UPLOAD_MB"])


def _can_view_submission(db, sub):
    """Own team, the admin, or a judge assigned to that event."""
    if session.get("is_admin"):
        return True
    me = current_team(db)
    if me and me["id"] == sub["team_id"]:
        return True
    j = current_judge(db)
    return bool(j and is_assigned(db, j["id"], sub["event_id"]))


def _get_submission(db, sub_id):
    sub = db.execute(
        """SELECT sub.*, t.name AS team_name, t.institution, e.title AS event_title, e.id AS ev_id
           FROM submissions sub JOIN teams t ON t.id=sub.team_id JOIN events e ON e.id=sub.event_id
           WHERE sub.id=?""", (sub_id,)).fetchone() or abort(404)
    if not _can_view_submission(db, sub):
        abort(403)
    return sub


@web_bp.route("/projects/<int:sub_id>")
def view_project(sub_id):
    db = get_db()
    sub = _get_submission(db, sub_id)
    files = projects.list_zip(sub["file_name"]) if sub["file_name"] else []
    back = url_for("web.dashboard")
    if session.get("is_admin"):
        back = url_for("web.admin_scores", event_id=sub["event_id"])
    elif current_judge(db):
        back = url_for("web.judge_scores", event_id=sub["event_id"])
    return render_template("project.html", sub=sub, files=files, back=back)


@web_bp.route("/projects/<int:sub_id>/download")
def download_project(sub_id):
    db = get_db()
    sub = _get_submission(db, sub_id)  # same permission check for both storage backends
    if not sub["file_name"] or not projects._valid_name(sub["file_name"]):
        abort(404)
    download_name = f"{team_code(sub['team_id'], current_app.config['TEAM_PREFIX'])}_{sub['original_name'] or 'project.zip'}"
    store = storage.current()
    if store.remote:
        # Private bucket: hand the browser a short-lived signed URL, never the service key.
        try:
            url = store.signed_url(sub["file_name"], current_app.config["SIGNED_URL_TTL"], download_name)
        except Exception as e:
            current_app.logger.error("signed URL failed for submission %s: %s", sub_id, e)
            abort(404)
        resp = redirect(url, code=302)
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Referrer-Policy"] = "no-referrer"
        return resp
    path = projects.file_path(sub["file_name"])
    if not path:
        abort(404)
    return send_file(path, as_attachment=True, download_name=download_name, mimetype="application/zip")


@web_bp.route("/projects/<int:sub_id>/file")
def view_project_file(sub_id):
    db = get_db()
    sub = _get_submission(db, sub_id)
    member = request.args.get("path", "")
    text = projects.read_zip_member(sub["file_name"], member) if sub["file_name"] else None
    if text is None:
        abort(404)
    return render_template("project_file.html", sub=sub, path=member, text=text)


@web_bp.route("/team/edit", methods=["GET", "POST"])
@team_required
def team_edit():
    db = get_db()
    me = current_team(db)
    if request.method == "POST":
        inst = request.form.get("institution", "").strip()
        lname = request.form.get("leader_name", "").strip()
        lphone = request.form.get("leader_phone", "").strip()
        lemail = request.form.get("leader_email", "").strip().lower()
        if not inst or not lname or not lphone:
            flash("Institution, leader name and phone are required.", "error")
        elif not EMAIL_RE.match(lemail):
            flash("Leader email looks invalid.", "error")
        else:
            conflict = db.execute("SELECT 1 FROM teams WHERE lower(leader_email)=lower(?) AND id<>?", (lemail, me["id"])).fetchone()
            if conflict:
                flash("Another team already uses this email.", "error")
            else:
                db.execute("UPDATE teams SET institution=?, leader_name=?, leader_phone=?, leader_email=? WHERE id=?",
                           (inst, lname, lphone, lemail, me["id"]))
                db.commit()
                audit(db, lemail, "update_team", "team", me["id"], "team profile updated")
                flash("Team profile updated.", "ok")
                return redirect(url_for("web.dashboard"))
    members = db.execute("SELECT * FROM members WHERE team_id=? ORDER BY id", (me["id"],)).fetchall()
    return render_template("team_edit.html", me=me, members=members)


# ----------------------------------------------------------------- admin
@web_bp.route("/admin/login", methods=["GET", "POST"])
@limiter.limit(LOGIN_LIMIT, methods=["POST"])
def admin_login():
    from auth import verify_admin
    if request.method == "POST":
        if verify_admin(request.form.get("password", "")):
            session.clear()
            session["is_admin"] = True
            session.permanent = True
            audit(db := get_db(), "admin", "admin_login", None, None, "admin logged in")
            return redirect(url_for("web.admin"))
        flash("Invalid admin credentials.", "error")
    return render_template("admin/login.html")


@web_bp.route("/admin/logout")
def admin_logout():
    session.clear()
    return redirect(url_for("web.index"))


@web_bp.route("/admin")
@admin_required
def admin():
    db = get_db()
    events = db.execute(
        """SELECT e.*,
                  (SELECT COUNT(*) FROM registrations r WHERE r.event_id=e.id) AS teams,
                  (SELECT COUNT(*) FROM scores s WHERE s.event_id=e.id) AS scored,
                  (SELECT COUNT(*) FROM submissions sub WHERE sub.event_id=e.id) AS submitted,
                  (SELECT COUNT(*) FROM judge_event_assignments j WHERE j.event_id=e.id) AS n_judges
           FROM events e ORDER BY starts_at""").fetchall()
    teams, page, total_pages, count = paginate(
        """SELECT t.*, (SELECT COUNT(*) FROM members m WHERE m.team_id=t.id)+1 AS size,
                  (SELECT COUNT(*) FROM registrations r WHERE r.team_id=t.id) AS n_events
           FROM teams t ORDER BY t.id DESC""", (), request.args.get("page", 1, type=int), 25)
    n_judges = db.execute("SELECT COUNT(*) FROM judges").fetchone()[0]
    return render_template("admin/dashboard.html", events=events, teams=teams, team_count=count,
                           n_judges=n_judges, page=page, total_pages=total_pages)


@web_bp.route("/admin/events/new", methods=["GET", "POST"])
@web_bp.route("/admin/events/<int:event_id>/edit", methods=["GET", "POST"])
@admin_required
def admin_event_form(event_id=None):
    db = get_db()
    ev = None
    if event_id:
        ev = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone() or abort(404)
    if request.method == "POST":
        f = request.form
        data = (f.get("title", "").strip(), f.get("category", "").strip(), f.get("description", "").strip(),
                f.get("venue", "").strip(), f.get("starts_at", "").strip())
        try:
            max_score = max(1, int(f.get("max_score", 100)))
        except ValueError:
            max_score = 100
        max_teams = f.get("max_teams", "").strip()
        try:
            max_teams = max(1, int(max_teams)) if max_teams else None
        except ValueError:
            max_teams = None
        if not all(data[:3]):
            flash("Title, category and description are required.", "error")
        else:
            try:
                if ev:
                    db.execute("UPDATE events SET title=?, category=?, description=?, venue=?, starts_at=?, max_score=?, max_teams=? WHERE id=?",
                               data + (max_score, max_teams, ev["id"]))
                    flash("Event updated.", "ok")
                    audit(db, None, "update_event", "event", ev["id"], f"event '{data[0]}' updated")
                else:
                    # max_teams used to be hard-coded to NULL here, so new events ignored the capacity field.
                    new_id = db.insert("INSERT INTO events (title, category, description, venue, starts_at, max_score, max_teams, status, created_at)"
                                       " VALUES (?,?,?,?,?,?,?,'upcoming',?)", data + (max_score, max_teams, now_iso()))
                    flash("Event created.", "ok")
                    audit(db, None, "create_event", "event", new_id, f"event '{data[0]}' created")
                db.commit()
                return redirect(url_for("web.admin"))
            except Exception:
                db.rollback()
                flash("Failed to save event.", "error")
    return render_template("admin/event_form.html", ev=ev)


def _publish(db, ev, actor="admin"):
    """Average every judge's scores into the published table and flip to Results.
    Returns an error string, or None on success."""
    if ev["status"] not in ("closed", "results"):
        return f"Close the event (move it to {STATUSES['closed']}) before publishing results."
    compute_final_scores(db, ev["id"])
    db.execute("UPDATE events SET status='results' WHERE id=?", (ev["id"],))
    db.commit()
    audit(db, actor, "publish_results", "event", ev["id"], f"results published for {ev['title']}")
    return None


@web_bp.route("/admin/events/<int:event_id>/status", methods=["POST"])
@admin_required
def admin_set_status(event_id):
    db = get_db()
    ev = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone() or abort(404)
    status = request.form.get("status")
    if status not in STATUSES:
        abort(400)
    if status != ev["status"] and status not in VALID_TRANSITIONS.get(ev["status"], []):
        flash(f"Cannot move from {STATUSES[ev['status']]} to {STATUSES[status]}.", "error")
        return redirect(request.referrer or url_for("web.admin"))
    if status == "results":
        # Publishing from the dashboard now also averages the judges' scores.
        err = _publish(db, ev)
        flash(err or "Results published. Scores are the average of all judges.", "error" if err else "ok")
        return redirect(request.referrer or url_for("web.admin"))
    db.execute("UPDATE events SET status=? WHERE id=?", (status, event_id))
    db.commit()
    audit(db, "admin", "set_event_status", "event", event_id,
          f"event '{ev['title']}' -> {STATUSES[status]}")
    flash(f"Event marked {STATUSES[status]}.", "ok")
    return redirect(request.referrer or url_for("web.admin"))


@web_bp.route("/admin/events/<int:event_id>/delete", methods=["POST"])
@admin_required
def admin_delete_event(event_id):
    db = get_db()
    ev = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone() or abort(404)
    files = [r[0] for r in db.execute(
        "SELECT file_name FROM submissions WHERE event_id=? AND file_name IS NOT NULL", (event_id,))]
    db.execute("DELETE FROM events WHERE id=?", (event_id,))
    db.commit()
    for fn in files:
        projects.delete_file(fn)
    audit(db, "admin", "delete_event", "event", event_id, f"event '{ev['title']}' deleted")
    flash("Event deleted.", "ok")
    return redirect(url_for("web.admin"))


def _event_judges(db, event_id):
    return db.execute(
        """SELECT j.id, j.name, j.email FROM judge_event_assignments a JOIN judges j ON j.id=a.judge_id
           WHERE a.event_id=? ORDER BY j.name""", (event_id,)).fetchall()


@web_bp.route("/admin/events/<int:event_id>/scores", methods=["GET", "POST"])
@admin_required
def admin_scores(event_id):
    db = get_db()
    ev = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone() or abort(404)
    judges = _event_judges(db, event_id)
    teams = db.execute(
        """SELECT t.id, t.name, t.institution, s.score, s.remarks, sub.id AS sub_id,
                  sub.project_title, sub.github_url, sub.file_name
           FROM registrations r JOIN teams t ON t.id=r.team_id
           LEFT JOIN scores s ON s.team_id=t.id AND s.event_id=r.event_id
           LEFT JOIN submissions sub ON sub.team_id=t.id AND sub.event_id=r.event_id
           WHERE r.event_id=? ORDER BY t.name""", (event_id,)).fetchall()
    progress = judge_progress(db, event_id)
    if request.method == "POST":
        if ev["status"] == "results" and not request.form.get("publish"):
            flash("Results are published. Unpublish the event before changing scores.", "warn")
            return redirect(url_for("web.admin_scores", event_id=event_id))
        compute_final_scores(db, event_id)
        bad = 0
        for t in teams:
            remarks = request.form.get(f"remarks_{t['id']}", "").strip()[:300] or None
            if t["id"] in progress:
                # Judged team: the score is the judges' average; admin only edits the public remark.
                db.execute("UPDATE scores SET remarks=? WHERE team_id=? AND event_id=?",
                           (remarks, t["id"], event_id))
                continue
            raw = request.form.get(f"score_{t['id']}", "").strip()
            if raw == "":
                db.execute("DELETE FROM scores WHERE team_id=? AND event_id=?", (t["id"], event_id))
                continue
            try:
                val = float(raw)
                if not 0 <= val <= ev["max_score"]:
                    raise ValueError
            except ValueError:
                bad += 1
                continue
            db.execute(
                """INSERT INTO scores (team_id, event_id, score, remarks) VALUES (?,?,?,?)
                   ON CONFLICT(team_id, event_id) DO UPDATE SET score=excluded.score, remarks=excluded.remarks""",
                (t["id"], event_id, val, remarks))
        db.commit()
        audit(db, "admin", "set_scores", "event", event_id, f"scores saved for {ev['title']}")
        if bad:
            flash(f"{bad} score(s) skipped: must be a number from 0 to {ev['max_score']}.", "warn")
        else:
            flash("Scores saved.", "ok")
        if request.form.get("publish") and not bad:
            err = _publish(db, ev)
            flash(err or "Leaderboard published.", "error" if err else "ok")
        return redirect(url_for("web.admin_scores", event_id=event_id))
    expected = len(judges) * len(teams)
    done = sum(1 for t in teams for j in judges if j["id"] in progress.get(t["id"], {}).get("scores", {}))
    return render_template("admin/scores.html", ev=ev, teams=teams, judges=judges,
                           progress=progress, expected=expected, done=done)


@web_bp.route("/admin/teams/<int:team_id>")
@admin_required
def admin_team(team_id):
    db = get_db()
    t = db.execute("SELECT * FROM teams WHERE id=?", (team_id,)).fetchone() or abort(404)
    members = db.execute("SELECT * FROM members WHERE team_id=?", (team_id,)).fetchall()
    evs = db.execute(
        """SELECT e.*, sub.id AS sub_id FROM registrations r JOIN events e ON e.id=r.event_id
           LEFT JOIN submissions sub ON sub.event_id=e.id AND sub.team_id=r.team_id
           WHERE r.team_id=? ORDER BY e.starts_at""", (team_id,)).fetchall()
    return render_template("admin/team.html", t=t, members=members, evs=evs)


@web_bp.route("/admin/teams/<int:team_id>/delete", methods=["POST"])
@admin_required
def admin_delete_team(team_id):
    db = get_db()
    t = db.execute("SELECT * FROM teams WHERE id=?", (team_id,)).fetchone() or abort(404)
    files = [r[0] for r in db.execute(
        "SELECT file_name FROM submissions WHERE team_id=? AND file_name IS NOT NULL", (team_id,))]
    db.execute("DELETE FROM teams WHERE id=?", (team_id,))
    db.commit()
    for fn in files:
        projects.delete_file(fn)
    audit(db, "admin", "delete_team", "team", team_id, f"team '{t['name']}' deleted")
    flash("Team removed.", "ok")
    return redirect(url_for("web.admin"))


# ---- judges (admin side) ----
@web_bp.route("/admin/judges", methods=["GET", "POST"])
@admin_required
def admin_judges():
    db = get_db()
    errors = []
    if request.method == "POST":
        # Admin creates judge logins and hands each judge their email + password.
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        if not name:
            errors.append("Judge name is required.")
        if not EMAIL_RE.match(email):
            errors.append("Judge email looks invalid.")
        if len(pw) < 8:
            errors.append("Password must be at least 8 characters.")
        if not errors and db.execute("SELECT 1 FROM judges WHERE lower(email)=lower(?)", (email,)).fetchone():
            errors.append("A judge with this email already exists.")
        if not errors:
            new_id = db.insert("INSERT INTO judges (name, email, password_hash, created_at) VALUES (?,?,?,?)",
                               (name, email, generate_password_hash(pw), now_iso()))
            db.commit()
            audit(db, "admin", "create_judge", "judge", new_id, f"judge '{name}' created by admin")
            flash(f"Judge {name} created. Share their email and password with them.", "ok")
            return redirect(url_for("web.admin_judges"))
    judges = db.execute("SELECT * FROM judges ORDER BY name").fetchall()
    judge_list = []
    for j in judges:
        jd = dict(j)
        jd["events"] = db.execute(
            """SELECT e.id, e.title FROM judge_event_assignments a
               JOIN events e ON e.id=a.event_id WHERE a.judge_id=? ORDER BY e.starts_at""", (j["id"],)).fetchall()
        jd["n_scores"] = db.execute("SELECT COUNT(*) FROM judge_scores WHERE judge_id=?", (j["id"],)).fetchone()[0]
        judge_list.append(jd)
    events = db.execute("SELECT * FROM events ORDER BY starts_at").fetchall()
    return render_template("admin/judges.html", judges=judge_list, events=events, errors=errors)


def _assign(db, judge_id, event_id):
    if not db.execute("SELECT 1 FROM judges WHERE id=?", (judge_id,)).fetchone() or \
       not db.execute("SELECT 1 FROM events WHERE id=?", (event_id,)).fetchone():
        abort(400)
    try:
        db.execute("INSERT INTO judge_event_assignments (judge_id, event_id) VALUES (?,?)", (judge_id, event_id))
        db.commit()
        audit(db, "admin", "assign_judge", "judge_event", event_id, f"judge {judge_id} assigned to event {event_id}")
        return True
    except Exception:
        db.rollback()
        return False


@web_bp.route("/admin/judges/assign", methods=["POST"])
@admin_required
def admin_assign_judge_form():
    # The old form always posted to the first event's URL, so the Event dropdown was ignored.
    db = get_db()
    judge_id = request.form.get("judge_id", type=int)
    event_ids = request.form.getlist("event_id", type=int)
    if not judge_id or not event_ids:
        flash("Pick a judge and at least one event.", "warn")
        return redirect(url_for("web.admin_judges"))
    added = sum(_assign(db, judge_id, eid) for eid in event_ids)
    flash(f"Judge assigned to {added} event(s)." if added else "Judge was already assigned to those events.",
          "ok" if added else "warn")
    return redirect(url_for("web.admin_judges"))


@web_bp.route("/admin/events/<int:event_id>/assign-judge", methods=["POST"])
@admin_required
def admin_assign_judge(event_id):
    db = get_db()
    judge_id = request.form.get("judge_id", type=int)
    if not judge_id:
        abort(400)
    if _assign(db, judge_id, event_id):
        flash("Judge assigned.", "ok")
    else:
        flash("Judge already assigned to this event.", "warn")
    return redirect(request.referrer or url_for("web.admin_judges"))


@web_bp.route("/admin/judges/<int:judge_id>/unassign/<int:event_id>", methods=["POST"])
@admin_required
def admin_unassign_judge(judge_id, event_id):
    db = get_db()
    before = _judged_teams(db, event_id)
    db.execute("DELETE FROM judge_event_assignments WHERE judge_id=? AND event_id=?", (judge_id, event_id))
    # A removed judge's scores no longer count towards the average.
    db.execute("DELETE FROM judge_scores WHERE judge_id=? AND event_id=?", (judge_id, event_id))
    db.commit()
    _refresh_event_scores(db, event_id, before)
    audit(db, "admin", "unassign_judge", "judge_event", event_id, f"judge {judge_id} removed from event {event_id}")
    flash("Judge unassigned and their scores for that event removed.", "ok")
    return redirect(request.referrer or url_for("web.admin_judges"))


@web_bp.route("/admin/judges/<int:judge_id>/delete", methods=["POST"])
@admin_required
def admin_delete_judge(judge_id):
    db = get_db()
    j = db.execute("SELECT * FROM judges WHERE id=?", (judge_id,)).fetchone() or abort(404)
    ev_ids = [r[0] for r in db.execute("SELECT DISTINCT event_id FROM judge_scores WHERE judge_id=?", (judge_id,))]
    before = {eid: _judged_teams(db, eid) for eid in ev_ids}
    db.execute("DELETE FROM judges WHERE id=?", (judge_id,))
    db.commit()
    for eid in ev_ids:
        _refresh_event_scores(db, eid, before[eid])
    audit(db, "admin", "delete_judge", "judge", judge_id, f"judge '{j['name']}' deleted")
    flash(f"Judge {j['name']} removed.", "ok")
    return redirect(url_for("web.admin_judges"))


@web_bp.route("/admin/judges/<int:judge_id>/password", methods=["POST"])
@admin_required
def admin_judge_password(judge_id):
    db = get_db()
    j = db.execute("SELECT * FROM judges WHERE id=?", (judge_id,)).fetchone() or abort(404)
    pw = request.form.get("password", "")
    if len(pw) < 8:
        flash("New password must be at least 8 characters.", "error")
    else:
        db.execute("UPDATE judges SET password_hash=? WHERE id=?", (generate_password_hash(pw), judge_id))
        db.commit()
        audit(db, "admin", "reset_judge_password", "judge", judge_id, f"password reset for {j['email']}")
        flash(f"Password updated for {j['name']}.", "ok")
    return redirect(url_for("web.admin_judges"))


def _judged_teams(db, event_id):
    return {r[0] for r in db.execute("SELECT DISTINCT team_id FROM judge_scores WHERE event_id=?", (event_id,))}


def _refresh_event_scores(db, event_id, judged_before):
    """Re-average after judge scores change. Teams that just lost their last judge
    score drop out of the published table instead of keeping a stale average
    (teams that were never judged keep any score the admin entered directly)."""
    now_judged = _judged_teams(db, event_id)
    for team_id in judged_before - now_judged:
        db.execute("DELETE FROM scores WHERE team_id=? AND event_id=?", (team_id, event_id))
    db.commit()
    compute_final_scores(db, event_id)


# ----------------------------------------------------------------- judges
@web_bp.route("/judge/register", methods=["GET", "POST"])
@limiter.limit(LOGIN_LIMIT, methods=["POST"])
def judge_register():
    db = get_db()
    if current_judge(db):
        return redirect(url_for("web.judge_dashboard"))
    invite = current_app.config["JUDGE_INVITE_CODE"]
    errors = []
    if request.method == "POST":
        if not invite:
            abort(403)
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        pw2 = request.form.get("password2", "")
        import hmac
        if not hmac.compare_digest(request.form.get("invite_code", "").strip(), invite):
            errors.append("That invite code is wrong. Ask the organisers for it.")
        if not name:
            errors.append("Name is required.")
        if not EMAIL_RE.match(email):
            errors.append("Email looks invalid.")
        if len(pw) < 8:
            errors.append("Password must be at least 8 characters.")
        if pw != pw2:
            errors.append("Passwords don't match.")
        if not errors and db.execute("SELECT 1 FROM judges WHERE lower(email)=lower(?)", (email,)).fetchone():
            errors.append("A judge is already registered with this email.")
        if not errors:
            new_id = db.insert("INSERT INTO judges (name, email, password_hash, created_at) VALUES (?,?,?,?)",
                               (name, email, generate_password_hash(pw), now_iso()))
            db.commit()
            audit(db, email, "create_judge", "judge", new_id, f"judge '{name}' registered")
            flash("Judge registered. You can log in now. An organiser will assign you to events.", "ok")
            return redirect(url_for("web.judge_login"))
    return render_template("judge_register.html", errors=errors, invite_enabled=bool(invite))


@web_bp.route("/judge/login", methods=["GET", "POST"])
@limiter.limit(LOGIN_LIMIT, methods=["POST"])
def judge_login():
    db = get_db()
    if current_judge(db):
        return redirect(url_for("web.judge_dashboard"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        judge = db.execute("SELECT * FROM judges WHERE lower(email)=lower(?)", (email,)).fetchone()
        if judge and check_password_hash(judge["password_hash"], pw):
            session.clear()
            session["judge_id"] = judge["id"]
            session.permanent = True
            audit(db, email, "judge_login", "judge", judge["id"], "judge logged in")
            nxt = request.args.get("next", "")
            if not nxt or not is_safe_url(nxt):
                nxt = url_for("web.judge_dashboard")
            return redirect(nxt)
        flash("Wrong email or password.", "error")
    return render_template("judge_login.html")


@web_bp.route("/judge/logout")
def judge_logout():
    db = get_db()
    j = current_judge(db)
    if j:
        audit(db, j["email"], "judge_logout", "judge", j["id"], "judge logged out")
    session.pop("judge_id", None)
    return redirect(url_for("web.index"))


@web_bp.route("/judge/dashboard")
@judge_required
def judge_dashboard():
    db = get_db()
    me = current_judge(db)
    events = db.execute(
        """SELECT e.*,
                  (SELECT COUNT(*) FROM registrations r WHERE r.event_id=e.id) AS teams,
                  (SELECT COUNT(*) FROM submissions s WHERE s.event_id=e.id) AS submitted,
                  (SELECT COUNT(*) FROM judge_scores js JOIN registrations r
                       ON r.team_id=js.team_id AND r.event_id=js.event_id
                   WHERE js.event_id=e.id AND js.judge_id=?) AS mine
           FROM judge_event_assignments a JOIN events e ON e.id=a.event_id
           WHERE a.judge_id=? ORDER BY e.starts_at""", (me["id"], me["id"])).fetchall()
    return render_template("judge_dashboard.html", me=me, events=events)


@web_bp.route("/judge/events/<int:event_id>/scores", methods=["GET", "POST"])
@judge_required
def judge_scores(event_id):
    db = get_db()
    me = current_judge(db)
    ev = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone() or abort(404)
    if not is_assigned(db, me["id"], event_id):
        abort(403)
    # Each judge only sees and edits *their own* scores; the other judges' marks stay hidden.
    teams = db.execute(
        """SELECT t.id, t.name, t.institution, js.score, js.remarks,
                  sub.id AS sub_id, sub.project_title, sub.github_url, sub.file_name,
                  sub.original_name, sub.file_size, sub.notes, sub.updated_at AS sub_updated
           FROM registrations r JOIN teams t ON t.id=r.team_id
           LEFT JOIN judge_scores js ON js.team_id=t.id AND js.event_id=r.event_id AND js.judge_id=?
           LEFT JOIN submissions sub ON sub.team_id=t.id AND sub.event_id=r.event_id
           WHERE r.event_id=? ORDER BY t.name""", (me["id"], event_id)).fetchall()
    locked = ev["status"] == "results"
    if request.method == "POST":
        if locked:
            flash("Results are already published, so scores are locked.", "error")
            return redirect(url_for("web.judge_scores", event_id=event_id))
        bad, saved = 0, 0
        before = _judged_teams(db, event_id)
        for t in teams:
            raw = request.form.get(f"score_{t['id']}", "").strip()
            remarks = request.form.get(f"remarks_{t['id']}", "").strip()[:500] or None
            if raw == "":
                db.execute("DELETE FROM judge_scores WHERE judge_id=? AND team_id=? AND event_id=?",
                           (me["id"], t["id"], event_id))
                continue
            try:
                val = float(raw)
                if not 0 <= val <= ev["max_score"]:
                    raise ValueError
            except ValueError:
                bad += 1
                continue
            db.execute(
                """INSERT INTO judge_scores (judge_id, team_id, event_id, score, remarks, updated_at)
                   VALUES (?,?,?,?,?,?)
                   ON CONFLICT(judge_id, team_id, event_id) DO UPDATE SET
                       score=excluded.score, remarks=excluded.remarks, updated_at=excluded.updated_at""",
                (me["id"], t["id"], event_id, val, remarks, now_iso()))
            saved += 1
        db.commit()
        _refresh_event_scores(db, event_id, before)  # keep the (unpublished) averages current
        audit(db, me["email"], "judge_set_score", "event", event_id, f"{saved} score(s) for {ev['title']}")
        if bad:
            flash(f"{bad} score(s) skipped: must be a number from 0 to {ev['max_score']}.", "warn")
        else:
            flash(f"Saved {saved} score(s).", "ok")
        return redirect(url_for("web.judge_scores", event_id=event_id))
    scored = sum(1 for t in teams if t["score"] is not None)
    return render_template("judge_scores.html", me=me, ev=ev, teams=teams, locked=locked, scored=scored)
