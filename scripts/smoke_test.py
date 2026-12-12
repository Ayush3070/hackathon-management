"""
End-to-end smoke test against a RUNNING HACKFEST server, with CSRF switched on, through
real HTTP like a browser: 2 teams register, join "Hack the Prompt" and submit (a zip and
a folder), the admin creates 3 judges, the judges score, the admin publishes, and the
averages are checked on the API and the leaderboard page.

    python scripts/smoke_test.py http://localhost:8000 [--admin-pass techfest@admin]

Use a THROWAWAY database: it creates teams, judges and scores, and expects event 3 to be
the seeded "Hack the Prompt" event (max score 100) with no teams yet.
"""
import argparse
import io
import re
import sys
import uuid
import zipfile

import requests

CSRF_RE = re.compile(r'name="csrf_token"\s+value="([^"]+)"')


class Browser:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.s = requests.Session()

    def get(self, path, **kw):
        return self.s.get(self.base + path, **kw)

    def csrf(self, page):
        m = CSRF_RE.search(self.get(page).text)
        assert m, f"no CSRF token on {page}"
        return m.group(1)

    def post(self, path, data=None, page=None, files=None, **kw):
        data = dict(data or {})
        data["csrf_token"] = self.csrf(page or path)
        return self.s.post(self.base + path, data=data, files=files, **kw)


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        raise SystemExit(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--admin-user", default="admin")
    ap.add_argument("--admin-pass", default="techfest@admin")
    ap.add_argument("--event", type=int, default=3)
    a = ap.parse_args()
    ev = a.event
    tag = uuid.uuid4().hex[:6]

    print("CSRF")
    anon = Browser(a.base)
    r = anon.s.post(anon.base + "/login", data={"email": "x@y.z", "password": "nope"}, allow_redirects=False)
    check(r.status_code in (302, 400), f"POST without token rejected (HTTP {r.status_code})")

    print("teams")
    teams = {}
    for name, files in (("Alpha", "zip"), ("Beta", "folder")):
        b = Browser(a.base)
        email = f"{name.lower()}-{tag}@example.com"
        r = b.post("/register", {
            "team_name": f"{name} {tag}", "institution": "Smoke College", "leader_name": f"{name} Lead",
            "leader_email": email, "leader_phone": "+91 9876543210",
            "password": "password123", "password2": "password123",
            "m_name": ["Member Two"], "m_email": [""], "m_phone": [""], "m_year": ["SE"]})
        check("Team registered" in r.text, f"{name} registered")
        r = b.post(f"/events/{ev}/join", page=f"/events/{ev}")
        check(r.ok, f"{name} joined event {ev}")
        if files == "zip":
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr("alpha/app.py", "print('alpha')\n")
                zf.writestr("alpha/README.md", "# Alpha\n")
            payload = buf.getvalue()
            r = b.post(f"/events/{ev}/submit", {"project_title": "AlphaBot", "upload_mode": "zip",
                                                 "github_url": "github.com/alpha/bot"},
                       files={"project_zip": ("alpha.zip", payload, "application/zip")})
        else:
            payload = None
            r = b.post(f"/events/{ev}/submit", {"project_title": "BetaTool", "upload_mode": "folder",
                                                 "folder_paths": ["beta/main.py", "beta/node_modules/x.js"]},
                       files=[("project_folder", ("main.py", b"print('beta')\n", "text/plain")),
                              ("project_folder", ("x.js", b"junk", "text/plain"))])
        check("Project saved" in r.text, f"{name} submitted ({files})")
        sub = b.get("/api/team/submissions").json()["submissions"][0]
        tid = b.get("/api/team").json()["team"]["id"]
        teams[name] = dict(browser=b, id=tid, sub=sub, payload=payload)

    print("admin + judges")
    admin = Browser(a.base)
    r = admin.post("/admin/login", {"username": a.admin_user, "password": a.admin_pass})
    check(r.ok and "/admin" in r.url, "admin logged in")
    judge_ids = []
    for n in (1, 2, 3):
        r = admin.post("/admin/judges", {"name": f"Judge {n} {tag}", "email": f"j{n}-{tag}@example.com",
                                         "password": "password123"})
        check("created" in r.text, f"judge {n} created")
    html = admin.get("/admin/judges").text
    judge_ids = [int(m.group(1)) for m in re.finditer(r'<option value="(\d+)">Judge \d ' + tag + '</option>', html)]
    judge_ids = sorted(set(judge_ids))
    check(len(judge_ids) == 3, f"found 3 judge ids {judge_ids}")
    for jid in judge_ids:
        admin.post("/admin/judges/assign", {"judge_id": str(jid), "event_id": [str(ev)]}, page="/admin/judges")

    marks = {1: (82.5, 60), 2: (91, 70.5), 3: (70, 95)}  # (Alpha, Beta)
    judges = []
    for n, (sa, sb_) in marks.items():
        j = Browser(a.base)
        r = j.post("/judge/login", {"email": f"j{n}-{tag}@example.com", "password": "password123"})
        check("Judge" in r.text, f"judge {n} logged in")
        r = j.post(f"/judge/events/{ev}/scores", {f"score_{teams['Alpha']['id']}": str(sa),
                                                  f"score_{teams['Beta']['id']}": str(sb_)})
        check("Saved 2 score" in r.text, f"judge {n} scored Alpha={sa} Beta={sb_}")
        judges.append(j)

    print("download through the storage backend (judge)")
    r = judges[0].get(f"/projects/{teams['Alpha']['sub']['id']}/download", allow_redirects=False)
    if r.status_code == 302:
        loc = r.headers["Location"]
        check("token=" in loc, f"302 to a signed URL ({loc.split('?')[0]})")
        got = requests.get(loc).content
    else:
        got = r.content
    check(got == teams["Alpha"]["payload"], "downloaded zip is byte-identical to the upload")
    page = judges[0].get(f"/projects/{teams['Beta']['sub']['id']}").text
    check("beta/main.py" in page and "node_modules" not in page, "folder upload zipped without node_modules")
    outsider = teams["Beta"]["browser"].get(f"/projects/{teams['Alpha']['sub']['id']}/download", allow_redirects=False)
    check(outsider.status_code == 403, "other team gets 403 on download")

    print("publish")
    pub = admin.get(f"/api/events/{ev}/leaderboard").json()
    check(pub["leaderboard"] == [] and pub["published"] is False, "nothing public before publishing")
    for st in ("open", "closed", "results"):
        r = admin.post(f"/admin/events/{ev}/status", {"status": st}, page="/admin")
        check(r.ok, f"event -> {st}")
    board = anon.get(f"/api/events/{ev}/leaderboard").json()["leaderboard"]
    got = [(row["name"].split()[0], row["score"], row["rank"]) for row in board]
    exp_a = round((82.5 + 91 + 70) / 3, 2)
    exp_b = round((60 + 70.5 + 95) / 3, 2)
    print(f"  event board: {got}")
    check(got == [("Alpha", exp_a, 1), ("Beta", exp_b, 2)], f"averages Alpha={exp_a} Beta={exp_b}")
    overall = {row["name"].split()[0]: row["points"] for row in anon.get("/api/leaderboard").json()["leaderboard"]
               if tag in row["name"]}
    print(f"  overall points: {overall}")
    check(overall == {"Alpha": round(exp_a, 1), "Beta": round(exp_b, 1)}, "overall leaderboard points")
    html = anon.get("/leaderboard").text
    check(f"Alpha {tag}" in html and f"Beta {tag}" in html, "leaderboard page shows both teams")
    r = judges[0].post(f"/judge/events/{ev}/scores", {f"score_{teams['Alpha']['id']}": "0"})
    check("locked" in r.text, "judge scores locked after publishing")
    print("SMOKE TEST PASSED")


if __name__ == "__main__":
    main()
