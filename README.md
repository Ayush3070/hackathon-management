<div align="center">

<img src="docs/banner.png" alt="HACKFEST '26 banner" width="100%" />

# 🚀 HACKFEST '26 · Hackathon Management Platform

**Run a college hackathon end to end: team registration, project submissions, fair judging and live leaderboards.**

[![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-3.x-000000?style=for-the-badge&logo=flask&logoColor=white)](https://flask.palletsprojects.com/)
[![Postgres](https://img.shields.io/badge/Neon-Postgres-00E599?style=for-the-badge&logo=postgresql&logoColor=white)](https://neon.com/)
[![SQLite](https://img.shields.io/badge/SQLite-local-003B57?style=for-the-badge&logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Node.js](https://img.shields.io/badge/Node.js-realtime-339933?style=for-the-badge&logo=nodedotjs&logoColor=white)](https://nodejs.org/)
<br/>
[![Render](https://img.shields.io/badge/Deployed%20on-Render-46E3B7?style=for-the-badge&logo=render&logoColor=white)](https://hackfest-627a.onrender.com)
[![Docker](https://img.shields.io/badge/Docker-ready-2496ED?style=for-the-badge&logo=docker&logoColor=white)](#deployment)
[![Tests](https://img.shields.io/badge/tests-55%20passing-brightgreen?style=for-the-badge&logo=pytest&logoColor=white)](#tests)
[![Last commit](https://img.shields.io/github/last-commit/Ayush3070/hackathon-management?style=for-the-badge&color=ff69b4)](https://github.com/Ayush3070/hackathon-management/commits/main)

### [🌐 Live Demo](https://hackfest-627a.onrender.com) · [⚡ Quick Start](#quick-start) · [🧑‍⚖️ Judging Flow](#judging) · [⚙️ Configuration](#configuration) · [🚢 Deploy](#deployment)

</div>

> [!TIP]
> The live demo runs on Render's free plan, so the first load can take ~30 seconds while it wakes up.

---

## ✨ Features

<table>
<tr>
<td width="50%" valign="top">

### 👥 Teams
Sign up with a unique team code, add 2 to 6 members, edit the team and reset a forgotten password by email.

### 📅 Events
Browse events, join or leave them, and follow each event's lifecycle:
`Upcoming` → `Live` → `Judging` → `Results`

### 📦 Project Submissions
Submit a **GitHub link**, a **.zip** or a **whole folder** (zipped on the server; `node_modules`, `.git` and `venv` skipped). Submissions lock once judging starts.

</td>
<td width="50%" valign="top">

### 🧑‍⚖️ Judging
Judges get their own login, browse each team's files in a built-in **code viewer**, and give private scores and remarks. Judges never see each other's marks.

### 🏆 Results & Leaderboards
Each team's score is the **average of every judge** who scored it. Event and overall leaderboards update the moment results are published.

### 🛠️ Admin Console
Create events, manage teams and judges, assign judges, review every score, and read the audit log.

</td>
</tr>
</table>

**Plus:** 📢 live announcements (Neon Realtime) · 🌗 dark & light themes · 📱 mobile-friendly · 🔒 CSRF protection & login rate limits · 🔌 JSON API under `/api`

## 🧰 Tech stack

| Layer | Tech |
|---|---|
| Backend | Python 3.12, Flask 3, Flask-WTF (CSRF), Flask-Limiter |
| Frontend | Jinja templates, plain CSS (dark/light themes, responsive) |
| Database | SQLite locally, Neon Postgres in production |
| File storage | Local `uploads/` folder, or Neon Object Storage / Cloudflare R2 / AWS S3 |
| Email | Brevo HTTPS API, or any SMTP server |
| Realtime (optional) | Node.js 20+, `@neon/realtime` |
| Hosting | Render (Blueprint in `render.yaml`), gunicorn, Docker |


### 🏗️ Architecture

```mermaid
flowchart LR
    U["👩‍💻 Teams / 🧑‍⚖️ Judges / 🛠️ Admin"] --> F["🐍 Flask app<br/>(gunicorn)"]
    F --> DB[("🗄️ Neon Postgres<br/>or SQLite")]
    F --> S[("📦 Object Storage<br/>or local uploads/")]
    F --> M["✉️ Brevo / SMTP<br/>reset emails"]
    R["⚡ Node realtime API"] --> DB
    R -. live announcements .-> U
```

## 📁 Project structure

```
hackathon-management/
├── app.py              # app factory and entry point (python app.py)
├── web.py              # all web pages: teams, events, admin, judges
├── api.py              # JSON API (/api/...)
├── models.py           # schema, migrations and demo seed data
├── db.py               # SQLite / Postgres switch
├── storage.py          # local / S3 / Supabase file storage
├── mailer.py           # password-reset emails (Brevo or SMTP)
├── projects.py         # submission upload and file-browser helpers
├── auth.py             # login decorators and rate limits
├── templates/          # Jinja HTML templates (admin/ holds the admin pages)
├── static/             # CSS and theme background images
├── realtime/           # optional Node.js live announcements service
├── migrations/         # Alembic migrations (optional)
├── sql/schema.sql      # full Postgres schema
├── scripts/            # SQLite → Postgres migration, smoke test, schema export
├── tests/              # pytest suite
├── .env.example        # every setting, with comments
├── NEON_SETUP.md       # step-by-step guide for Neon Postgres + storage
├── render.yaml         # Render deploy Blueprint
├── Dockerfile / Procfile
└── requirements.txt
```

---

<a id="quick-start"></a>

## ⚡ Run it locally (step by step)

> [!IMPORTANT]
> The quickest way runs the app on **SQLite with local file uploads**: no database server, no cloud accounts, nothing to sign up for.

### 1️⃣ Install the prerequisites

- **Python 3.10 or newer** (3.12 recommended): https://www.python.org/downloads/
  Check it with `python3 --version` (on Windows: `python --version`).
- **Git**: https://git-scm.com/downloads
- *(Only for the optional realtime board)* **Node.js 20 or newer**: https://nodejs.org

### 2️⃣ Clone the repository

```bash
git clone https://github.com/Ayush3070/hackathon-management.git
cd hackathon-management
```

### 3️⃣ Create and activate a virtual environment

macOS / Linux:
```bash
python3 -m venv venv
source venv/bin/activate
```

Windows (PowerShell):
```powershell
python -m venv venv
venv\Scripts\Activate.ps1
```
> [!NOTE]
> If PowerShell blocks the script, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, or use Command Prompt with `venv\Scripts\activate.bat`.

You'll see `(venv)` at the start of your terminal prompt when it's active.

### 4️⃣ Install the dependencies

```bash
pip install -r requirements.txt
```

### 5️⃣ Create your `.env` file

Create a file named `.env` in the project folder with these lines:

```env
SECRET_KEY=change-me-to-any-long-random-string
ADMIN_USER=admin
ADMIN_PASS=admin123
SESSION_COOKIE_SECURE=false
```

To generate a strong `SECRET_KEY`:
```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

> [!WARNING]
> **Don't just copy `.env.example` as-is for local use.** It's set up for production: `SECRET_KEY` and `ADMIN_PASS` are empty, `DATABASE_URL` is a placeholder (the app tries to connect to it and fails), and `SESSION_COOKIE_SECURE=true` breaks login over `http://localhost` in Safari. If you start from it, fill in `SECRET_KEY` and `ADMIN_PASS`, clear `DATABASE_URL` and `S3_BUCKET`, and set `SESSION_COOKIE_SECURE=false`.

`.env` is git-ignored, so your secrets never get committed.

### 6️⃣ Start the app

```bash
python app.py
```

You should see `Running on http://127.0.0.1:8000`. On first start the app creates `techfest.db` (SQLite), the `uploads/` and `logs/` folders, and seeds four demo events.

> [!TIP]
> Port 8000 busy? Start it on another port with `PORT=5000 python app.py` (Windows PowerShell: `$env:PORT=5000; python app.py`).

### 7️⃣ Try it out

| Page | URL |
|---|---|
| Home | http://localhost:8000 |
| Register a team | http://localhost:8000/register |
| Admin console | http://localhost:8000/admin (log in with your `ADMIN_USER` / `ADMIN_PASS`) |
| Judge login | http://localhost:8000/judge/login |
| Leaderboard | http://localhost:8000/leaderboard |
| JSON API | http://localhost:8000/api/events |

#### 🎯 A quick end-to-end test run
1. Register a team at `/register` and join an event.
2. In the admin console, open **Judges**, create a judge, and assign them to that event.
3. Back as the team, open the event from your dashboard and **Submit project** (a GitHub link is fastest).
4. In the admin console, click **Start** on the event (it goes Live), then **Close** (it moves to Judging).
5. Log in as the judge at `/judge/login` and score the project.
6. As admin, open **Review & scores** and click **Save & publish**. The leaderboard updates.

Without email set up, the forgot-password page shows the reset link right on screen, so you can test that flow locally too.

### 8️⃣ Stop the app

Press `Ctrl + C` in the terminal. Run `deactivate` to leave the virtual environment. Next time, just activate it again (step 3) and run `python app.py`.

To start fresh with an empty database, stop the app and delete `techfest.db`.

---

## ☁️ Optional: run locally against Neon Postgres and cloud storage

The app switches backends from environment variables alone:

- `DATABASE_URL` set → **Postgres** (use Neon's pooled connection string). Empty → SQLite.
- `S3_BUCKET` + `AWS_*` keys set → project zips go to a **private S3-compatible bucket** (Neon Object Storage, Cloudflare R2, AWS S3). Empty → local `uploads/`.
- `BREVO_API_KEY` or `SMTP_HOST` set → password-reset links are **emailed**.

Copy `.env.example` to `.env`, fill in the values, keep `SESSION_COOKIE_SECURE=false` while on `http://localhost`, and run `python app.py`. Tables are created automatically on first start.

The full walkthrough, from creating a Neon account to the storage bucket keys, is in **[NEON_SETUP.md](NEON_SETUP.md)**.

To move existing SQLite data into Postgres:
```bash
python scripts/migrate_sqlite_to_postgres.py
```

## 📢 Optional: live announcements (Node.js)

A live **announcements** board: any row added to `public.announcements` reaches every subscriber instantly. It needs a Neon project with Realtime enabled.

1. Install the Node dependencies:
   ```bash
   npm install
   ```
2. Pull the Neon credentials into `.env.local` (needs the [Neon CLI](https://neon.com/docs/reference/neon-cli)):
   ```bash
   neon env pull --service postgres --service realtime --file .env.local
   ```
   This provides `DATABASE_URL`, `NEON_REALTIME_URL` and `NEON_REALTIME_SECRET`.
3. Run it:
   ```bash
   npm run realtime:demo          # end-to-end check, prints "PASS: subscriber received the new row"
   npm run realtime:api           # terminal 1: the API
   npm run realtime:subscribe     # terminal 2: subscribe, then insert a row and watch it arrive
   ```

| File | What it does |
| --- | --- |
| `realtime/schema.sql` | the `announcements` table |
| `realtime/queries.mjs` | the live query (latest 20 announcements) |
| `realtime/server.mjs` | API: `POST /realtime/announcements/live` returns the sealed query; `POST /realtime/announcements` inserts a row |
| `realtime/subscriber.mjs` | client that subscribes with `@neon/realtime/client` |
| `realtime/demo.mjs` | end-to-end proof: subscribe, insert, wait for the change |

Keep `NEON_REALTIME_SECRET` server-side only. Before production, put an admin check in front of `POST /realtime/announcements`.

---

<a id="tests"></a>

## 🧪 Running the tests

With the virtual environment active:

```bash
pytest
```

This runs on SQLite with mocked storage (55 tests pass, 2 Postgres-only tests are skipped). To run all 57 against Postgres:

```bash
TEST_DATABASE_URL=<a throwaway Neon branch URL> pytest
```

> [!CAUTION]
> The Postgres run **wipes the `public` schema** before each test. Use a separate Neon branch or a local database, never production.

**Smoke test:** with the app running on a fresh database, `python scripts/smoke_test.py http://localhost:8000 --admin-pass <your ADMIN_PASS>` drives the whole flow over real HTTP with CSRF on (2 teams register and submit, 3 judges score, results publish) and ends with `SMOKE TEST PASSED`.

<a id="judging"></a>

## 🧑‍⚖️ How judging works

```mermaid
flowchart LR
    A["🛠️ Admin creates<br/>judges & events"] --> B["👥 Teams submit<br/>projects"]
    B --> C["🔒 Event moves<br/>to Judging"]
    C --> D["🧑‍⚖️ Judges score<br/>privately"]
    D --> E["📊 Admin reviews<br/>& publishes"]
    E --> F["🏆 Leaderboard<br/>updates"]
```

1. **Admin → Judges**: create a login (name, email, password) for each judge and tick the events they judge.
2. **Team leaders** open an event from their dashboard → *Submit project*: a GitHub link, a .zip, or a whole folder. They can update it until the event moves to **Judging**, then submissions lock.
3. **Judges** log in at `/judge/login`, open an event and see every team's project: file browser, code viewer, zip download, GitHub link and the team's notes. Each judge enters their own score and private remarks.
4. **Admin → Review & scores** shows every judge's score per team, the average and the progress (e.g. 7/9 scores in). Close the event, then *Publish*: each team's score is the **average of all judges who scored it**.
5. Publishing locks the judges' scores. *Unpublish* to reopen them. Events with no judges still work: the admin types final scores directly.

<a id="configuration"></a>

## ⚙️ Configuration

All settings are environment variables (or lines in `.env`). See `.env.example` for comments on each.

| Variable | Default | What it does |
|---|---|---|
| `SECRET_KEY` | **required** | signs sessions |
| `ADMIN_USER` / `ADMIN_PASS` | `admin` / `techfest@admin` | admin login; change before going online |
| `SESSION_COOKIE_SECURE` | `false` | `true` only when served over HTTPS |
| `PORT` | `8000` | port for `python app.py` |
| `DATABASE_URL` | empty | Postgres URL (Neon pooled string). Empty = SQLite |
| `TECHFEST_DB` | `./techfest.db` | SQLite file, used when `DATABASE_URL` is empty |
| `DB_CONNECT_RETRIES` | `3` | retries while a sleeping Neon database wakes |
| `UPLOAD_DIR` | `./uploads` | local folder for project zips (not public) |
| `MAX_UPLOAD_MB` | `50` | max project upload size |
| `S3_BUCKET` + `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` / `AWS_ENDPOINT_URL_S3` / `AWS_REGION` | empty | store zips in a private S3-compatible bucket (`S3_*` names also accepted) |
| `SUPABASE_URL` / `SUPABASE_SERVICE_KEY` / `SUPABASE_BUCKET` | empty | alternative: Supabase Storage (used only if no S3 bucket is set) |
| `SIGNED_URL_TTL` | `60` | seconds a judge's download link stays valid |
| `BREVO_API_KEY` | empty | send reset emails through Brevo's HTTPS API (wins over SMTP) |
| `SMTP_HOST` / `SMTP_PORT` / `SMTP_USER` / `SMTP_PASS` | empty | send reset emails over SMTP |
| `MAIL_FROM` | empty | sender address for emails |
| `PUBLIC_BASE_URL` | empty | site address used in emailed links |
| `SHOW_RESET_TOKEN` | `true` without email, `false` with it | dev only: show the reset link on screen |
| `JUDGE_INVITE_CODE` | empty | if set, judges can self-register at `/judge/register` with this code |
| `TRUST_PROXY` | `false` | `true` behind Render/Railway/Nginx so rate limits see real IPs |
| `RATELIMIT_ENABLED` | `true` | 10 login/sign-up attempts per minute per IP |
| `FEST_NAME` / `FEST_TAGLINE` / `TEAM_PREFIX` | `HACKFEST '26` / … / `HF26` | branding and team-code prefix |
| `MIN_MEMBERS` / `MAX_MEMBERS` | `2` / `6` | team size limits |

<a id="deployment"></a>

## 🚢 Deployment

### 🟢 Render (recommended)
The repo ships a Blueprint in `render.yaml` with two free services in Singapore: the Flask app and the Node realtime API. In Render, choose **New → Blueprint**, pick this repo, and fill in the secrets it asks for (`DATABASE_URL`, `ADMIN_PASS`, the `AWS_*` storage keys, `BREVO_API_KEY`, `PUBLIC_BASE_URL`). Every push to `main` redeploys automatically.

### 🐳 Docker
```bash
docker build -t hackfest .
docker run -p 8000:8000 --env-file .env hackfest
```

### 🖥️ Any other host
Run `pip install -r requirements.txt`, then start with
`gunicorn -w 2 --threads 4 --timeout 120 -b 0.0.0.0:$PORT app:app` (same as the `Procfile`).

> [!IMPORTANT]
> **Before going online:** set `SECRET_KEY`, `ADMIN_PASS`, `SESSION_COOKIE_SECURE=true`, `TRUST_PROXY=true`, `SHOW_RESET_TOKEN=false`, email settings and `PUBLIC_BASE_URL`. Back up the database (`pg_dump` with Neon's direct, non-pooled string) before the fest.

## 🗃️ Schema changes

Add a new numbered entry to `MIGRATIONS` in `models.py` (use `IF NOT EXISTS`), then run `python scripts/render_schema.py` to refresh `sql/schema.sql` (a test fails if you forget). Optional explicit upgrades: `alembic -c migrations/alembic.ini upgrade head`.

## 🩺 Troubleshooting

| Problem | Fix |
|---|---|
| `RuntimeError: SECRET_KEY environment variable is required` | add `SECRET_KEY=...` to `.env` (step 5) |
| Admin login keeps sending you back to the login page | set `SESSION_COOKIE_SECURE=false` for `http://localhost` (Safari drops secure cookies over http) |
| Admin password doesn't work | check `ADMIN_PASS` in `.env`; an empty `ADMIN_PASS=` line means an empty password |
| App tries to connect to Postgres and fails (`password authentication failed`) | clear `DATABASE_URL` in `.env` to use SQLite |
| `Address already in use` | another app uses port 8000; run with `PORT=5000` |
| `pip` or `python` not found on Windows | reinstall Python with **Add python.exe to PATH** ticked |
| `psycopg` install error | upgrade pip (`python -m pip install --upgrade pip`) and retry |

<details>
<summary><strong>📜 Changelog</strong></summary>

**v1.8**: mobile-friendly layout, hamburger menu, small-screen tweaks.

**v1.7**: password-reset email through Brevo's HTTPS API (works on hosts that block SMTP, like Render's free plan; 300 emails a day free); dark and light theme backgrounds (`static/img/bg-dark.webp`, `bg-light.webp`); Render Blueprint.

**v1.5**: live announcements with Neon Realtime.

**v1.4**: database moved to Neon Postgres (URL normalisation, retries while a sleeping compute wakes, pooled endpoint); new `S3Storage` backend for Neon Object Storage, R2 or S3 with 60-second signed downloads; reset links emailed over SMTP; `TRUST_PROXY`; gunicorn 2 workers × 4 threads; `NEON_SETUP.md`; new tests.

**v1.3**: Supabase (Postgres + private Storage) when configured, SQLite + local uploads otherwise; `db.py` / `storage.py` abstractions; SQLite → Postgres migration script, smoke test, `.env.example`. Fixed Alembic revisions, `.gitignore` excluding migrations, duplicate log handlers, empty login redirects.

**v1.2**: project submissions (GitHub / zip / folder), judge project viewer, per-judge scoring, averaged results, admin review page, admin-created judge accounts, judge password reset. Fixed CSRF on every form, judge assignment, judge self-registration, password hash in `/api/team`, early leaderboard leaks, audit log saving, Max teams handling, reset token expiry, leaderboard paging, Safari login on localhost, and added 404/403/413 pages.

</details>

---

<div align="center">

Made with ❤️ by **[Ayush Mishra](https://github.com/Ayush3070)**

⭐ If this project helped you, give it a star!

</div>
