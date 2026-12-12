"""
HTML routes (server-rendered pages).
"""
from flask import (Blueprint, abort, flash, g, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash
from itsdangerous import URLSafeTimedSerializer, SignatureExpired, BadSignature

from models import (get_db, init_db, now_iso, team_code, event_leaderboard,
                    overall_leaderboard, audit, STATUSES, VALID_TRANSITIONS, SEED_EVENTS)
from auth import (current_team, team_required, admin_required, is_safe_url,
                  current_judge, judge_required, assigned_events)

web_bp = Blueprint("web", __name__)

EMAIL_RE = __import__("re").compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = __import__("re").compile(r"^\+?\d[\d\s-]{8,14}$")


def paginate(query, args=(), page=1, per_page=25):
    db = get_db()
    count = db.execute(f"SELECT COUNT(*) FROM ({query})", args).fetchone()[0]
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
    if ev["status"] not in ("upcoming", "open"):
        flash("Registrations for this event are closed.", "error")
    elif ev["max_teams"] is not None:
        n = db.execute("SELECT COUNT(*) FROM registrations WHERE event_id=?", (event_id,)).fetchone()[0]
        if n >= ev["max_teams"]:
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
        db.execute("DELETE FROM registrations WHERE team_id=? AND event_id=?", (me["id"], event_id))
        db.commit()
        audit(db, me["leader_email"], "leave_event", "event", event_id,
             f"team {me['name']} withdrew from {ev['title']}")
        flash(f"Withdrawn from {ev['title']}.", "ok")
    return redirect(request.referrer or url_for("web.events"))


@web_bp.route("/leaderboard")
def leaderboard():
    db = get_db()
    page = request.args.get("page", 1, type=int)
    published = db.execute("SELECT * FROM events WHERE status='results' ORDER BY starts_at").fetchall()
    boards = [(e, event_leaderboard(db, e["id"])[:5]) for e in published]
    overall, page, total_pages, count = paginate(
        """SELECT t.id, t.name, t.institution,
                  ROUND(SUM(s.score * 100.0 / e.max_score), 1) AS points,
                  COUNT(s.id) AS events_scored
           FROM scores s
           JOIN events e ON e.id = s.event_id AND e.status = 'results'
           JOIN teams t ON t.id = s.team_id
           GROUP BY t.id ORDER BY points DESC, t.name""",
        (), page)
    ranked, last, rank = [], None, 0
    for i, r in enumerate(overall, 1):
        if r["points"] != last:
            rank, last = i, r["points"]
        ranked.append(dict(r, rank=rank))
    return render_template("leaderboard.html", overall=ranked, boards=boards,
                           page=page, total_pages=total_pages)


# ----------------------------------------------------------------- team auth
@web_bp.route("/register", methods=["GET", "POST"])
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
            if db.execute("SELECT 1 FROM teams WHERE name=?", (team,)).fetchone():
                errors.append("That team name is taken.")
            if db.execute("SELECT 1 FROM teams WHERE leader_email=?", (lemail,)).fetchone():
                errors.append("A team is already registered with this leader email.")

        if not errors:
            try:
                cur = db.execute(
                    "INSERT INTO teams (name, institution, leader_name, leader_email, leader_phone, password_hash, created_at)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (team, inst, lname, lemail, lphone, generate_password_hash(pw), now_iso()))
                tid = cur.lastrowid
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
def login():
    db = get_db()
    if current_team(db):
        return redirect(url_for("web.dashboard"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        team = db.execute("SELECT * FROM teams WHERE leader_email=?", (email,)).fetchone()
        if team and check_password_hash(team["password_hash"], pw):
            session.clear()
            session["team_id"] = team["id"]
            session.permanent = True
            nxt = request.args.get("next", "")
            if not is_safe_url(nxt):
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
def forgot_password():
    db = get_db()
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        team = db.execute("SELECT * FROM teams WHERE leader_email=?", (email,)).fetchone()
        if team:
            token = _serializer().dumps(team["id"])
            db.execute("DELETE FROM password_reset_tokens WHERE team_id=? AND used=0", (team["id"],))
            db.execute(
                "INSERT INTO password_reset_tokens (team_id, token, expires_at, used, created_at)"
                " VALUES (?,?,?,0,?)",
                (team["id"], token, now_iso(), now_iso()))
            db.commit()
            audit(db, email, "request_password_reset", "team", team["id"], "reset token issued")
            # In production, send an email here. For now, show the token (dev only).
            flash("Reset token issued. In production this is sent by email.", "ok")
            return render_template("reset_show.html", token=token, team=team)
        flash("If that email exists, a reset link will be sent.", "ok")
    return render_template("forgot.html")


@web_bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    db = get_db()
    try:
        team_id = _serializer().loads(token, max_age=3600)
    except (SignatureExpired, BadSignature):
        abort(404)
    row = db.execute("SELECT * FROM password_reset_tokens WHERE token=? AND used=0", (token,)).fetchone()
    if not row:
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
    return render_template("reset.html")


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
        """SELECT e.*, s.score FROM registrations r JOIN events e ON e.id=r.event_id
           LEFT JOIN scores s ON s.event_id=e.id AND s.team_id=r.team_id
           WHERE r.team_id=? ORDER BY e.starts_at""", (me["id"],)).fetchall()
    ranks = {}
    for e in my_events:
        if e["status"] == "results":
            for row in event_leaderboard(db, e["id"]):
                if row["id"] == me["id"]:
                    ranks[e["id"]] = row["rank"]
    return render_template("dashboard.html", members=members, my_events=my_events, ranks=ranks)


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
            conflict = db.execute("SELECT 1 FROM teams WHERE leader_email=? AND id<>?", (lemail, me["id"])).fetchone()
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
                  (SELECT COUNT(*) FROM scores s WHERE s.event_id=e.id) AS scored
           FROM events e ORDER BY starts_at""").fetchall()
    teams, page, total_pages, count = paginate(
        """SELECT t.*, (SELECT COUNT(*) FROM members m WHERE m.team_id=t.id)+1 AS size,
                  (SELECT COUNT(*) FROM registrations r WHERE r.team_id=t.id) AS n_events
           FROM teams t ORDER BY t.id DESC""", (), request.args.get("page", 1, type=int), 25)
    return render_template("admin/dashboard.html", events=events, teams=teams,
                           page=page, total_pages=total_pages)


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
        max_teams = int(max_teams) if max_teams else None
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
                    cur = db.execute("INSERT INTO events (title, category, description, venue, starts_at, max_score, max_teams, status, created_at)"
                                     " VALUES (?,?,?,?,?,?,NULL,'upcoming',?)", data + (max_score, now_iso()))
                    flash("Event created.", "ok")
                    audit(db, None, "create_event", "event", cur.lastrowid, f"event '{data[0]}' created")
                db.commit()
                return redirect(url_for("web.admin"))
            except Exception:
                db.rollback()
                flash("Failed to save event.", "error")
    return render_template("admin/event_form.html", ev=ev)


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
    db.execute("UPDATE events SET status=? WHERE id=?", (status, event_id))
    db.commit()
    audit(db, None, "set_event_status", "event", event_id,
         f"event '{ev['title']}' -> {STATUSES[status]}")
    flash(f"Event marked {STATUSES[status]}.", "ok")
    return redirect(request.referrer or url_for("web.admin"))


@web_bp.route("/admin/events/<int:event_id>/delete", methods=["POST"])
@admin_required
def admin_delete_event(event_id):
    db = get_db()
    ev = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone() or abort(404)
    db.execute("DELETE FROM events WHERE id=?", (event_id,))
    db.commit()
    audit(db, None, "delete_event", "event", event_id, f"event '{ev['title']}' deleted")
    flash("Event deleted.", "ok")
    return redirect(url_for("web.admin"))


@web_bp.route("/admin/events/<int:event_id>/scores", methods=["GET", "POST"])
@admin_required
def admin_scores(event_id):
    db = get_db()
    ev = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone() or abort(404)
    teams = db.execute(
        """SELECT t.id, t.name, t.institution, s.score, s.remarks
           FROM registrations r JOIN teams t ON t.id=r.team_id
           LEFT JOIN scores s ON s.team_id=t.id AND s.event_id=r.event_id
           WHERE r.event_id=? ORDER BY t.name""", (event_id,)).fetchall()
    if request.method == "POST":
        bad = 0
        for t in teams:
            raw = request.form.get(f"score_{t['id']}", "").strip()
            remarks = request.form.get(f"remarks_{t['id']}", "").strip()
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
            audit(db, None, "set_score", "score", f"{t['id']}:{event_id}",
                 f"team {t['name']} event {ev['title']} score {val}")
        db.commit()
        if bad:
            flash(f"{bad} score(s) skipped: must be a number from 0 to {ev['max_score']}.", "warn")
        else:
            flash("Scores saved.", "ok")
        if request.form.get("publish") and not bad:
            db.execute("UPDATE events SET status='results' WHERE id=?", (event_id,))
            db.commit()
            audit(db, None, "publish_results", "event", event_id, f"results published for {ev['title']}")
            flash("Leaderboard published.", "ok")
        return redirect(url_for("web.admin_scores", event_id=event_id))
    return render_template("admin/scores.html", ev=ev, teams=teams)


@web_bp.route("/admin/teams/<int:team_id>")
@admin_required
def admin_team(team_id):
    db = get_db()
    t = db.execute("SELECT * FROM teams WHERE id=?", (team_id,)).fetchone() or abort(404)
    members = db.execute("SELECT * FROM members WHERE team_id=?", (team_id,)).fetchall()
    evs = db.execute("SELECT e.* FROM registrations r JOIN events e ON e.id=r.event_id WHERE r.team_id=?",
                     (team_id,)).fetchall()
    return render_template("admin/team.html", t=t, members=members, evs=evs)


@web_bp.route("/admin/teams/<int:team_id>/delete", methods=["POST"])
@admin_required
def admin_delete_team(team_id):
    db = get_db()
    t = db.execute("SELECT * FROM teams WHERE id=?", (team_id,)).fetchone() or abort(404)
    db.execute("DELETE FROM teams WHERE id=?", (team_id,))
    db.commit()
    audit(db, None, "delete_team", "team", team_id, f"team '{t['name']}' deleted")
    flash("Team removed.", "ok")
    return redirect(url_for("web.admin"))


@web_bp.route("/admin/judges")
@admin_required
def admin_judges():
    db = get_db()
    judges = db.execute("SELECT * FROM judges ORDER BY id DESC").fetchall()
    judge_list = []
    for j in judges:
        jd = dict(j)
        jd["events"] = db.execute(
            """SELECT e.id, e.title FROM judge_event_assignments j
               JOIN events e ON e.id=j.event_id WHERE j.judge_id=?""", (j["id"],)).fetchall()
        judge_list.append(jd)
    events = db.execute("SELECT * FROM events ORDER BY starts_at").fetchall()
    return render_template("admin/judges.html", judges=judge_list, events=events)


@web_bp.route("/admin/events/<int:event_id>/assign-judge", methods=["POST"])
@admin_required
def admin_assign_judge(event_id):
    db = get_db()
    judge_id = request.form.get("judge_id", type=int)
    if not judge_id:
        abort(400)
    try:
        db.execute("INSERT INTO judge_event_assignments (judge_id, event_id) VALUES (?,?)",
                   (judge_id, event_id))
        db.commit()
        audit(db, None, "assign_judge", "judge_event", f"{judge_id}:{event_id}",
             f"judge {judge_id} assigned to event {event_id}")
        flash("Judge assigned.", "ok")
    except Exception:
        db.rollback()
        flash("Judge already assigned to this event.", "warn")
    return redirect(url_for("web.admin_judges"))


@web_bp.route("/admin/judges/<int:judge_id>/unassign/<int:event_id>", methods=["POST"])
@admin_required
def admin_unassign_judge(judge_id, event_id):
    db = get_db()
    db.execute("DELETE FROM judge_event_assignments WHERE judge_id=? AND event_id=?", (judge_id, event_id))
    db.commit()
    flash("Judge unassigned.", "ok")
    return redirect(url_for("web.admin_judges"))


# ----------------------------------------------------------------- judges
@web_bp.route("/judge/register", methods=["GET", "POST"])
def judge_register():
    db = get_db()
    if current_judge(db):
        return redirect(url_for("web.judge_dashboard"))
    errors = []
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        pw2 = request.form.get("password2", "")
        if not name:
            errors.append("Name is required.")
        if not EMAIL_RE.match(email):
            errors.append("Email looks invalid.")
        if len(pw) < 8:
            errors.append("Password must be at least 8 characters.")
        if pw != pw2:
            errors.append("Passwords don't match.")
        if not errors and db.execute("SELECT 1 FROM judges WHERE email=?", (email,)).fetchone():
            errors.append("A judge is already registered with this email.")
        if not errors:
            db.execute("INSERT INTO judges (name, email, password_hash, created_at) VALUES (?,?,?,?)",
                       (name, email, generate_password_hash(pw), now_iso()))
            db.commit()
            audit(db, email, "create_judge", "judge", db.execute("SELECT last_insert_rowid()").fetchone()[0],
                 f"judge '{name}' registered")
            flash("Judge registered. You can log in now.", "ok")
            return redirect(url_for("web.judge_login"))
    return render_template("judge_register.html", errors=errors)


@web_bp.route("/judge/login", methods=["GET", "POST"])
def judge_login():
    db = get_db()
    if current_judge(db):
        return redirect(url_for("web.judge_dashboard"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        judge = db.execute("SELECT * FROM judges WHERE email=?", (email,)).fetchone()
        if judge and check_password_hash(judge["password_hash"], pw):
            session.clear()
            session["judge_id"] = judge["id"]
            session.permanent = True
            audit(db, email, "judge_login", "judge", judge["id"], "judge logged in")
            nxt = request.args.get("next", "")
            if not is_safe_url(nxt):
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
    events = assigned_events(db, me["id"])
    return render_template("judge_dashboard.html", me=me, events=events)


@web_bp.route("/judge/events/<int:event_id>/scores", methods=["GET", "POST"])
@judge_required
def judge_scores(event_id):
    db = get_db()
    me = current_judge(db)
    ev = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone() or abort(404)
    if not db.execute("SELECT 1 FROM judge_event_assignments WHERE judge_id=? AND event_id=?",
                      (me["id"], event_id)).fetchone():
        abort(403)
    teams = db.execute(
        """SELECT t.id, t.name, t.institution, s.score, s.remarks
           FROM registrations r JOIN teams t ON t.id=r.team_id
           LEFT JOIN scores s ON s.team_id=t.id AND s.event_id=r.event_id
           WHERE r.event_id=? ORDER BY t.name""", (event_id,)).fetchall()
    if request.method == "POST":
        for t in teams:
            raw = request.form.get(f"score_{t['id']}", "").strip()
            remarks = request.form.get(f"remarks_{t['id']}", "").strip()
            if raw == "":
                db.execute("DELETE FROM scores WHERE team_id=? AND event_id=?", (t["id"], event_id))
                continue
            try:
                val = float(raw)
                if not 0 <= val <= ev["max_score"]:
                    raise ValueError
            except ValueError:
                continue
            db.execute(
                """INSERT INTO scores (team_id, event_id, score, remarks) VALUES (?,?,?,?)
                   ON CONFLICT(team_id, event_id) DO UPDATE SET score=excluded.score, remarks=excluded.remarks""",
                (t["id"], event_id, val, remarks))
        db.commit()
        audit(db, me["email"], "judge_set_score", "score", f"{event_id}", f"scored event {ev['title']}")
        flash("Scores saved.", "ok")
        return redirect(url_for("web.judge_scores", event_id=event_id))
    return render_template("judge_scores.html", me=me, ev=ev, teams=teams)


@web_bp.errorhandler(404)
def not_found(_e):
    return render_template("404.html"), 404
