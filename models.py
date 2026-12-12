"""
Database schema, helpers and seed data for HACKFEST.
"""
import sqlite3
from datetime import datetime
from flask import g

BASE_DIR = None  # set by create_app
DB_PATH = None

STATUSES = {
    "upcoming": "Upcoming",
    "open": "Live",
    "closed": "Judging",
    "results": "Results out",
}

VALID_TRANSITIONS = {
    "upcoming": ["open"],
    "open": ["closed"],
    "closed": ["results"],
    "results": ["closed"],
}

SEED_EVENTS = [
    ("Code Sprint", "Competitive Coding",
     "Three rounds of algorithmic problems, increasing in difficulty. Fastest correct submissions win. Bring your own laptop.",
     "Lab 301", "2026-12-18T10:00", 100),
    ("Capture The Flag", "Cybersecurity",
     "Jeopardy-style CTF: web, crypto, forensics and OSINT. Flags look like HF26{...}.",
     "Lab 204", "2026-12-18T14:00", 500),
    ("Hack the Prompt", "AI / ML",
     "Build a useful tool on top of an LLM in 6 hours. Judged on usefulness, polish and demo.",
     "Seminar Hall", "2026-12-19T09:30", 100),
    ("UI Remix", "Design",
     "Redesign a real college portal screen. Figma or code, your call. Judged on clarity and craft.",
     "Design Studio", "2026-12-19T13:00", 50),
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS teams (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    institution TEXT NOT NULL,
    leader_name TEXT NOT NULL,
    leader_email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    leader_phone TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    email TEXT,
    phone TEXT,
    year TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    description TEXT NOT NULL,
    venue TEXT,
    starts_at TEXT,
    max_score INTEGER NOT NULL DEFAULT 100,
    max_teams INTEGER,
    status TEXT NOT NULL DEFAULT 'upcoming',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS registrations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    UNIQUE(team_id, event_id)
);
CREATE TABLE IF NOT EXISTS scores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    score REAL NOT NULL,
    remarks TEXT,
    UNIQUE(team_id, event_id)
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor TEXT,
    action TEXT NOT NULL,
    target_type TEXT,
    target_id INTEGER,
    detail TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS password_reset_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    token TEXT NOT NULL UNIQUE,
    expires_at TEXT NOT NULL,
    used INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS judges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS judge_event_assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    judge_id INTEGER NOT NULL REFERENCES judges(id) ON DELETE CASCADE,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    UNIQUE(judge_id, event_id)
);
"""


def get_db_path():
    return DB_PATH


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(app=None):
    db = sqlite3.connect(DB_PATH)
    db.executescript(SCHEMA)
    if db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0:
        now = datetime.now().isoformat(timespec="seconds")
        db.executemany(
            "INSERT INTO events (title, category, description, venue, starts_at, max_score, max_teams, status, created_at)"
            " VALUES (?,?,?,?,?,?,NULL,'upcoming',?)",
            [e + (now,) for e in SEED_EVENTS])
    db.commit()
    db.close()


def now_iso():
    return datetime.now().isoformat(timespec="seconds")


def team_code(team_id, prefix="HF26"):
    return f"{prefix}-{team_id:04d}"


def event_leaderboard(db, event_id):
    rows = db.execute(
        """SELECT t.id, t.name, t.institution, s.score, s.remarks
           FROM scores s JOIN teams t ON t.id = s.team_id
           WHERE s.event_id = ? ORDER BY s.score DESC, t.name""", (event_id,)).fetchall()
    ranked, last_score, rank = [], None, 0
    for i, r in enumerate(rows, 1):
        if r["score"] != last_score:
            rank, last_score = i, r["score"]
        ranked.append(dict(r, rank=rank))
    return ranked


def overall_leaderboard(db):
    rows = db.execute(
        """SELECT t.id, t.name, t.institution,
                  ROUND(SUM(s.score * 100.0 / e.max_score), 1) AS points,
                  COUNT(s.id) AS events_scored
           FROM scores s
           JOIN events e ON e.id = s.event_id AND e.status = 'results'
           JOIN teams t ON t.id = s.team_id
           GROUP BY t.id ORDER BY points DESC, t.name""").fetchall()
    ranked, last, rank = [], None, 0
    for i, r in enumerate(rows, 1):
        if r["points"] != last:
            rank, last = i, r["points"]
        ranked.append(dict(r, rank=rank))
    return ranked


def audit(db, actor, action, target_type=None, target_id=None, detail=None):
    db.execute(
        "INSERT INTO audit_log (actor, action, target_type, target_id, detail, created_at)"
        " VALUES (?,?,?,?,?,?)",
        (actor, action, target_type, target_id, detail, now_iso()))
