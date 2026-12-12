"""
JSON API endpoints.
"""
from flask import Blueprint, jsonify, request, g
from werkzeug.security import check_password_hash

from models import get_db, now_iso, team_code, event_leaderboard, audit, STATUSES
from auth import current_team, admin_required, is_safe_url

api_bp = Blueprint("api", __name__)


def _require_team():
    db = get_db()
    me = current_team(db)
    if not me:
        return None, (jsonify({"error": "authentication required"}), 401)
    return me, None


# ---- events ----
@api_bp.route("/events", methods=["GET"])
def api_events():
    db = get_db()
    cat = request.args.get("category")
    page = request.args.get("page", 1, type=int)
    per_page = request.args.get("per_page", 25, type=int)
    q = "SELECT e.*, (SELECT COUNT(*) FROM registrations r WHERE r.event_id=e.id) AS teams FROM events e"
    args = ()
    if cat:
        q += " WHERE category=?"
        args = (cat,)
    offset = (page - 1) * per_page
    rows = db.execute(q + " ORDER BY starts_at LIMIT ? OFFSET ?", args + (per_page, offset)).fetchall()
    count = db.execute(f"SELECT COUNT(*) FROM ({q}) AS sub", args).fetchone()[0]
    return jsonify({
        "events": [dict(r) for r in rows],
        "page": page, "per_page": per_page, "total": count,
    })


@api_bp.route("/events/<int:event_id>", methods=["GET"])
def api_event(event_id):
    db = get_db()
    ev = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
    if not ev:
        return jsonify({"error": "not found"}), 404
    return jsonify(dict(ev))


# ---- leaderboards ----
@api_bp.route("/leaderboard", methods=["GET"])
def api_leaderboard():
    db = get_db()
    from models import overall_leaderboard
    board = overall_leaderboard(db)
    return jsonify({"leaderboard": board})


@api_bp.route("/events/<int:event_id>/leaderboard", methods=["GET"])
def api_event_leaderboard(event_id):
    db = get_db()
    ev = db.execute("SELECT status FROM events WHERE id=?", (event_id,)).fetchone()
    if not ev:
        return jsonify({"error": "not found"}), 404
    # Before this check, the API leaked scores while judging was still in progress.
    if ev["status"] != "results":
        return jsonify({"leaderboard": [], "published": False})
    return jsonify({"leaderboard": event_leaderboard(db, event_id), "published": True})


# ---- team ----
@api_bp.route("/team", methods=["GET"])
def api_team():
    me, err = _require_team()
    if err:
        return err
    db = get_db()
    members = db.execute("SELECT * FROM members WHERE team_id=? ORDER BY id", (me["id"],)).fetchall()
    return jsonify({
        # never send the password hash to the browser
        "team": {k: me[k] for k in me.keys() if k != "password_hash"},
        "members": [dict(m) for m in members],
        "team_code": team_code(me["id"]),
    })


@api_bp.route("/team/events", methods=["GET"])
def api_team_events():
    me, err = _require_team()
    if err:
        return err
    db = get_db()
    rows = db.execute(
        """SELECT e.*, CASE WHEN e.status='results' THEN s.score END AS score
           FROM registrations r JOIN events e ON e.id=r.event_id
           LEFT JOIN scores s ON s.event_id=e.id AND s.team_id=r.team_id
           WHERE r.team_id=? ORDER BY e.starts_at""", (me["id"],)).fetchall()
    return jsonify({"events": [dict(r) for r in rows]})


@api_bp.route("/team/submissions", methods=["GET"])
def api_team_submissions():
    me, err = _require_team()
    if err:
        return err
    db = get_db()
    rows = db.execute(
        """SELECT sub.id, sub.event_id, e.title AS event_title, sub.project_title, sub.github_url,
                  sub.original_name, sub.file_size, sub.notes, sub.updated_at
           FROM submissions sub JOIN events e ON e.id=sub.event_id
           WHERE sub.team_id=? ORDER BY e.starts_at""", (me["id"],)).fetchall()
    return jsonify({"submissions": [dict(r) for r in rows]})


@api_bp.route("/events/<int:event_id>/join", methods=["POST"])
def api_join_event(event_id):
    me, err = _require_team()
    if err:
        return err
    db = get_db()
    ev = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
    if not ev:
        return jsonify({"error": "not found"}), 404
    if ev["status"] not in ("upcoming", "open"):
        return jsonify({"error": "registrations closed"}), 400
    if ev["max_teams"] is not None:
        n = db.execute("SELECT COUNT(*) FROM registrations WHERE event_id=?", (event_id,)).fetchone()[0]
        if n >= ev["max_teams"]:
            return jsonify({"error": "event at capacity"}), 400
    try:
        db.execute("INSERT INTO registrations (team_id, event_id, created_at) VALUES (?,?,?)",
                   (me["id"], event_id, now_iso()))
        db.commit()
        audit(db, me["leader_email"], "api_register_event", "event", event_id,
             f"team {me['name']} joined {ev['title']}")
        return jsonify({"ok": True})
    except Exception:
        db.rollback()
        return jsonify({"error": "already registered"}), 409


# ---- admin ----
@api_bp.route("/admin/events", methods=["GET"])
@admin_required
def api_admin_events():
    db = get_db()
    rows = db.execute("SELECT * FROM events ORDER BY starts_at").fetchall()
    return jsonify({"events": [dict(r) for r in rows]})


@api_bp.route("/admin/audit", methods=["GET"])
@admin_required
def api_admin_audit():
    db = get_db()
    page = request.args.get("page", 1, type=int)
    per_page = request.args.get("per_page", 25, type=int)
    offset = (page - 1) * per_page
    rows = db.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ? OFFSET ?",
                      (per_page, offset)).fetchall()
    count = db.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
    return jsonify({"audit": [dict(r) for r in rows], "page": page, "per_page": per_page, "total": count})
