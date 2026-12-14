# HACKFEST '26: techfest registration, projects, judging & leaderboard

## Run it (Mac)
    cd techfest
    python3 -m venv venv && source venv/bin/activate
    pip install -r requirements.txt
    SECRET_KEY=anything python3 app.py

Open http://localhost:8000 · Admin: http://localhost:8000/admin (admin / techfest@admin)

An existing techfest.db upgrades itself on start (new tables are created automatically).

## Run it on Neon (v1.4)
Copy `.env.example` to `.env`, fill in the Neon values, and start the app as usual.
Postgres is used when `DATABASE_URL` is set (Neon's pooled string); project zips go to a
private S3-compatible bucket when `S3_BUCKET` and its keys are set (Neon Object Storage,
or Cloudflare R2 / AWS S3). Password-reset links are emailed when `SMTP_*` is set.
Step by step, from sign-up to going online: **NEON_SETUP.md**.
With no `.env` the app runs on SQLite + `uploads/` as before. (`SUPABASE_*` storage still works.)

## How judging works (v1.2)
1. **Admin → Judges**: create a login (name, email, password) for each judge and tick the events they judge.
2. **Team leaders** open an event from their console → *Submit project*: GitHub link, a .zip,
   or a whole folder (zipped on the server; node_modules/.git/venv are skipped). They can update it
   until the event moves to **Judging**, then submissions lock.
3. **Judges** log in at /judge/login, open an event and see every team's project: file browser,
   code viewer, zip download, GitHub link and the team's notes. Each judge enters their own score
   and private remarks. Judges can't see each other's marks.
4. **Admin → Review & scores** shows every judge's score per team, the average and the progress
   (e.g. 7/9 scores in). Close the event, then *Publish*: each team's score = **average of all
   judges who scored it**. Event + overall leaderboards use those averages.
   Events with no judges still work: the admin types final scores directly.
5. Results lock the judges' scores. *Unpublish* to reopen them.

## Settings (environment variables)
| Variable | Default | What |
|---|---|---|
| SECRET_KEY | required | session signing |
| ADMIN_USER / ADMIN_PASS | admin / techfest@admin | change before going online |
| MAX_UPLOAD_MB | 50 | max project upload |
| UPLOAD_DIR | ./uploads | where project zips are stored (not public) |
| JUDGE_INVITE_CODE | (empty) | if set, judges can self-register at /judge/register with this code |
| SESSION_COOKIE_SECURE | false | set true when serving over HTTPS |
| SHOW_RESET_TOKEN | true without SMTP, false with it | dev: show the password-reset link on screen |
| SMTP_HOST / SMTP_PORT / SMTP_USER / SMTP_PASS / MAIL_FROM | (empty) | SMTP_HOST set = email reset links |
| PUBLIC_BASE_URL | (empty) | site address used in emailed links, e.g. https://hackfest.onrender.com |
| TRUST_PROXY | false | true behind Render/Railway/Nginx so rate limits see real visitor IPs |
| RATELIMIT_ENABLED | true | 10 login/sign-up attempts per minute per IP |
| DATABASE_URL | (empty) | Postgres URL (Neon pooled string, host ends in -pooler). Empty = SQLite |
| DB_CONNECT_RETRIES | 3 | connection retries while a sleeping Neon database wakes |
| TECHFEST_DB | ./techfest.db | SQLite file, used when DATABASE_URL is empty |
| S3_BUCKET + AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY / AWS_ENDPOINT_URL_S3 / AWS_REGION | (empty) | store zips in that private bucket (Neon Object Storage, R2, S3). `S3_*` names also accepted |
| SUPABASE_URL / SUPABASE_SERVICE_KEY / SUPABASE_BUCKET | (empty) | alternative: Supabase Storage bucket (used only if no S3 bucket is set) |
| SIGNED_URL_TTL | 60 | seconds a signed download link stays valid |

## Tests
    pytest                                    # SQLite + mocked storage (55 run, 2 Postgres-only skipped)
    TEST_DATABASE_URL=<a throwaway Neon branch's URL> pytest                       # all 57 on Postgres
The Postgres run wipes that database's `public` schema before each test: use a separate Neon
branch or a local database, never your production branch. `scripts/smoke_test.py <url>` drives a running server end to end with CSRF on.

## Schema changes
Edit `MIGRATIONS` in models.py (add a new numbered entry, all `IF NOT EXISTS`), then run
`python scripts/render_schema.py` to refresh `sql/schema.sql` (a test fails if you forget).
Optional explicit upgrades: `alembic -c migrations/alembic.ini upgrade head` (uses DATABASE_URL or TECHFEST_DB).

## Before going online
Set SECRET_KEY, ADMIN_PASS, SESSION_COOKIE_SECURE=true (HTTPS), TRUST_PROXY=true, SHOW_RESET_TOKEN=false,
SMTP_* and PUBLIC_BASE_URL. Back up the Neon database (pg_dump with the direct string) before the fest.

## Changelog v1.4
- Database moves to **Neon** Postgres: URLs are normalised (`postgres://`, missing `sslmode`), connections
  retry while a scaled-to-zero Neon compute wakes, pooled (`-pooler`) endpoint supported as before.
- New storage backend `S3Storage` (boto3, path-style, SigV4): **Neon Object Storage**, Cloudflare R2 or AWS S3.
  Reads `S3_*` or Neon's own `AWS_*` variable names. Signed downloads keep the 60 s expiry and file name.
- Password-reset links are now **emailed** over SMTP (`mailer.py`) instead of the TODO; shown on screen only
  in dev with no SMTP.
- `TRUST_PROXY` (ProxyFix) so rate limits and links work behind Render/Railway; gunicorn runs 2 workers x 4 threads.
- `supabase/schema.sql` → `sql/schema.sql`; `SUPABASE_SETUP.md` → `NEON_SETUP.md`; migration script pushes
  uploads to whichever bucket is configured. New tests in `tests/test_neon.py`.

## Changelog v1.3
- New: runs on Supabase (Postgres + private Storage bucket) when `.env` says so; SQLite + local
  uploads otherwise. `db.py` hides the engine differences; `storage.py` stores zips locally or in
  the bucket; judges/admins download through 60-second signed links behind the same permission checks.
- New: `supabase/schema.sql`, `scripts/migrate_sqlite_to_postgres.py` (keeps ids, resets sequences,
  optional upload push), `scripts/smoke_test.py`, `.env.example`, `SUPABASE_SETUP.md`.
- Fixed: Alembic revisions ran on SQLite only and 0002 referenced a `judges` table no revision created;
  `.gitignore` excluded the migration files; logging added a duplicate file handler per app instance;
  logging in without `?next=` sent an empty redirect header.

## Changelog v1.2
- New: project submissions (GitHub / zip / folder), judge project viewer, per-judge scoring,
  averaged results, admin review page, admin-created judge accounts, judge password reset.
- Fixed: CSRF token was printed as text so every real form POST failed (400); judge "Assign"
  ignored the chosen event; anyone could self-register as a judge; /api/team exposed the password
  hash; /api/events/<id>/leaderboard leaked scores before results; publishing skipped the
  Judging stage; audit log entries were never saved; new events ignored Max teams; bad Max teams
  input crashed; reset tokens stored the wrong expiry and the reset page lost the email;
  leaderboard page 2 re-ranked from #1; admin team count showed only the current page;
  "Log in to register" button submitted an empty login; quotes in team/event names broke delete
  confirmations; global 50-requests/hour limit would lock out a whole college Wi-Fi;
  Secure-cookie default broke login on http://localhost in Safari; app-wide 404/403/413 pages.

## Live queries (Neon Realtime, beta)

A live **announcements** board: any row added to `public.announcements` reaches every subscriber instantly.

| File | What it does |
| --- | --- |
| `realtime/schema.sql` | the table (primary key = stable replica identity, no RLS) |
| `realtime/queries.mjs` | the live query: `SELECT id, title, created_at FROM announcements ORDER BY id DESC LIMIT 20` |
| `realtime/server.mjs` | trusted API: `POST /realtime/announcements/live` returns the **sealed** query; `POST /realtime/announcements` inserts and returns the write's `txid` |
| `realtime/subscriber.mjs` | client: fetches the sealed query and subscribes with `@neon/realtime/client` |
| `realtime/demo.mjs` | end-to-end proof: subscribe, insert, wait for the change |

Setup (already done for the `hackfest` project): `neon init ... --services postgres,realtime`, `neon deploy`,
`neon env pull --service postgres --service realtime --file .env.local`, then `npm install`.

```bash
npm run realtime:demo          # prints "PASS: subscriber received the new row"
npm run realtime:api           # terminal 1
npm run realtime:subscribe     # terminal 2 - then insert a row anywhere (SQL editor, Python) and watch it arrive
```
Keep `NEON_REALTIME_SECRET` server-side only; a sealed query is a short-lived bearer token (renew via `renew()` before `expiresAt`).
Before production, put an admin-auth check in front of `POST /realtime/announcements`.

## Theme backgrounds
`static/img/bg-dark.webp` shows in dark mode and `static/img/bg-light.webp` in light mode (set via `--bg-photo` in `static/style.css`, with a light veil `--bg-veil` for text contrast). Swap either file to change the look.

## Password-reset email (Brevo)
Set `BREVO_API_KEY` and `MAIL_FROM` on your host. The app sends reset links over Brevo's HTTPS API, which works on hosts that block SMTP ports, like Render's free plan. SMTP_* still works as a fallback. Free plan: 300 emails a day.
