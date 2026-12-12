# Running HACKFEST '26 on Neon (v1.4)

One Neon project gives you both halves of the backend:

| What | Where it lives | Free plan |
|---|---|---|
| Teams, judges, events, scores | **Neon Postgres** | 1 GB storage, 100 CU-hours/month, sleeps after 5 min idle and wakes in under a second |
| Project zips | **Neon Object Storage** (private bucket, S3-compatible) | 5 GB per project |

Judges download zips through 60-second signed links, exactly like before.
Without a `.env` the app still runs on SQLite + the local `uploads/` folder.

---

## Part A: Create your Neon account and project (10 minutes)

1. Open **https://console.neon.tech/signup**.
2. Sign up with **GitHub**, **Google**, or email. No credit card is needed for the Free plan.
3. Neon asks you to create your first project. Fill in:
   - **Project name:** `hackfest-26`
   - **Postgres version:** leave the default
   - **Cloud provider:** AWS
   - **Region:** **AWS Asia Pacific (Singapore)** (`aws-ap-southeast-1`). It's the closest to India,
     and Object Storage only works in Singapore, Frankfurt, Ohio and N. Virginia. The region
     can't be changed later.
   - Click **Create project**.
4. You land on the project dashboard. The default branch is `production` (or `main`) and the
   default database is `neondb`. Keep both.

## Part B: Copy the database connection string

1. Click **Connect** (top of the dashboard / sidebar).
2. Check: Branch = `production`, Database = `neondb`, Role = `neondb_owner`.
3. Make sure **Connection pooling** is **ON** (it is by default). The host now contains `-pooler`.
4. Click **Copy snippet** / copy the connection string. It looks like:

       postgresql://neondb_owner:npg_xxxxx@ep-misty-violet-123456-pooler.c-5.ap-southeast-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require

5. Paste it as `DATABASE_URL` in your `.env` (Part E). Treat it like a password.

> Use the pooled string (with `-pooler`) for the app. The non-pooled one is only for one-off
> tools like `pg_dump`.

## Part C: Create the tables (optional, the app does it too)

1. Sidebar → **SQL Editor**.
2. Open `sql/schema.sql` from this folder, copy all of it, paste it, click **Run**.
3. Sidebar → **Tables**: you should see `teams`, `members`, `events`, `judges`, `submissions`,
   `judge_scores`, `scores` and friends.

It's safe to run more than once. If you skip it, the app creates the same tables on first start.

## Part D: Create the storage bucket and its keys

1. On your branch, open the **Object storage** tab → **New bucket**.
   - **Name:** `submissions`
   - **Access level:** **Private** (this can't be changed later, so don't pick public_read).
   - Click **Create**.
2. Click **Connect** again → open the **Storage** tab → choose **Parameters only**.
3. Click **Reveal credential**, then **Copy credentials**. You get four lines:

       AWS_ACCESS_KEY_ID=nak_live_...
       AWS_SECRET_ACCESS_KEY=nsk_live_...
       AWS_ENDPOINT_URL_S3=https://br-....storage.c-5.ap-southeast-1.aws.neon.tech
       AWS_REGION=ap-southeast-1

4. Paste them into `.env` (Part E), plus `S3_BUCKET=submissions`.

The secret key can read and delete every zip. Keep it in `.env` or your host's secret settings only,
never in git or in the browser. The app only uses it on the server.

## Part E: Fill in `.env` and run locally

    cd "techfest 3"
    cp .env.example .env
    python -c "import secrets; print(secrets.token_hex(32))"     # paste as SECRET_KEY

Fill in `SECRET_KEY`, `ADMIN_PASS`, `DATABASE_URL`, `S3_BUCKET` and the four `AWS_*` lines.
For local testing on http://localhost also set `SESSION_COOKIE_SECURE=false` and `TRUST_PROXY=false`.

    python3 -m venv venv && source venv/bin/activate      # Windows: venv\Scripts\activate
    pip install -r requirements.txt
    python3 app.py

Open http://localhost:8000. `logs/techfest.log` should show:

    HACKFEST startup (db=postgres postgresql://neondb_owner:***@ep-...-pooler..., storage=s3, mail=...)

Quick check: register a team, join an event, upload a zip. In Neon → **Object storage** →
`submissions` you'll see the file; in **Tables** → `teams` you'll see the team.

## Part F: Move your old data (skip on a fresh start)

If you already have teams in `techfest.db` and zips in `uploads/`:

    python scripts/migrate_sqlite_to_postgres.py --sqlite techfest.db --push-uploads --upload-dir uploads --dry-run
    python scripts/migrate_sqlite_to_postgres.py --sqlite techfest.db --push-uploads --upload-dir uploads --truncate

It copies every row with the same ids, resets the id counters, checks the counts, and uploads
each zip to the bucket. `--truncate` clears the 4 demo events the app seeded on first start.
Keep `techfest.db` and `uploads/` as your backup.

## Part G: Email for "forgot password" (needed for production)

Any SMTP service works. Easiest free option, **Brevo** (300 emails/day):

1. Sign up at brevo.com → **SMTP & API** → **SMTP** tab → **Generate a new SMTP key**.
2. In `.env`:

       SMTP_HOST=smtp-relay.brevo.com
       SMTP_PORT=587
       SMTP_USER=<the SMTP login Brevo shows>
       SMTP_PASS=<the SMTP key>
       MAIL_FROM=HACKFEST '26 <your-verified-sender@yourcollege.edu>
       PUBLIC_BASE_URL=https://your-live-site-address

3. Verify the sender address in Brevo (**Senders & IPs**), or mail lands in spam.

(Gmail also works: turn on 2-Step Verification, create an App Password, then
`SMTP_HOST=smtp.gmail.com`, `SMTP_USER=you@gmail.com`, `SMTP_PASS=<app password>`.)

Once SMTP is set, reset links go by email and are never shown on screen.

## Part H: Put it online (Render example)

1. Push the code to a **private** GitHub repo (`.env` is git-ignored; check it isn't committed).
2. render.com → **New → Web Service** → pick the repo. Region: **Singapore**.
3. Build command `pip install -r requirements.txt`, start command:
   `gunicorn -w 2 --threads 4 --timeout 120 -b 0.0.0.0:$PORT app:app`
4. **Environment** → add every line from your `.env` (not the file itself), with
   `SESSION_COOKIE_SECURE=true`, `TRUST_PROXY=true`, `SHOW_RESET_TOKEN=false`, and
   `PUBLIC_BASE_URL=https://<your-service>.onrender.com`.
5. Deploy, open the URL, log in at `/admin` with your new `ADMIN_PASS`.

Render's free tier sleeps after 15 minutes idle (first visit then takes ~30-60 s). For fest days,
use the $7/month Starter instance so it stays awake. Railway or Koyeb work the same way.

## Backups and safety

- Neon keeps a restore window (6 hours on Free, longer on paid). Before the fest, take a manual
  dump with the **direct** (non-pooler) string: `pg_dump "<direct url>" > hackfest-backup.sql`.
- Never run `pytest` with `TEST_DATABASE_URL` pointing at your real database: the test suite wipes it.
  Create a separate Neon branch (**Branches → New branch**) for tests.
- Free plan limits per project: 1 GB database, 5 GB files, 5 GB transfer a month. For a college fest
  that's plenty; if many teams upload 50 MB zips, watch Object storage usage on the Overview page.
