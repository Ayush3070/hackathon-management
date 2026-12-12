# HACKFEST '26: techfest registration & leaderboard

## Run it (Mac)
    cd techfest
    python3 -m venv venv && source venv/bin/activate
    pip install -r requirements.txt
    python3 app.py

Open http://localhost:8000
Admin panel: http://localhost:8000/admin  (admin / techfest@admin)

## What's inside
- Team registration (leader + 1 to 5 members), unique Team IDs (HF26-0001...)
- Leader login and team console: joined events, scores, ranks
- Events with categories and status: Upcoming -> Live -> Judging -> Results out
- Admin control room: create/edit/delete events, start/close them, enter scores,
  publish leaderboards, view/remove teams
- Overall leaderboard normalises every event to 100 points

## Customise
Top of app.py: FEST_NAME, FEST_TAGLINE, TEAM_PREFIX, MIN/MAX_MEMBERS, admin login.
Seed events live in SEED_EVENTS (used on first run only). Delete techfest.db to start fresh.

Before putting it online: change SECRET_KEY and ADMIN_PASS, and add CSRF protection (Flask-WTF).
