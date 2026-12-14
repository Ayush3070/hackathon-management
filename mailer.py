"""
Outgoing email (password-reset links) over plain SMTP.

Works with any SMTP provider: Brevo (300 mails/day free), Resend, Mailgun, Amazon SES,
or a Gmail account with an App Password. Configure with:

    SMTP_HOST, SMTP_PORT (587 = STARTTLS, 465 = SSL), SMTP_USER, SMTP_PASS,
    MAIL_FROM ("HACKFEST '26 <no-reply@yourcollege.edu>")

Or, on hosts that block SMTP ports (Render's free tier blocks 465/587), send over HTTPS
with Brevo's API instead: set BREVO_API_KEY and MAIL_FROM. The API wins when both are set.

When neither BREVO_API_KEY nor SMTP_HOST is set, mail is disabled and send() returns False, so the app falls back
to the dev behaviour (SHOW_RESET_TOKEN shows the link on screen).
"""
import json
import os
import re
import smtplib
import urllib.request
import ssl
from email.message import EmailMessage


def settings():
    host = (os.environ.get("SMTP_HOST") or "").strip()
    if not host:
        return None
    port = int(os.environ.get("SMTP_PORT", "587"))
    user = (os.environ.get("SMTP_USER") or "").strip()
    return dict(host=host, port=port, user=user,
                password=os.environ.get("SMTP_PASS") or "",
                sender=(os.environ.get("MAIL_FROM") or user or "no-reply@localhost").strip())


def brevo_key():
    return (os.environ.get("BREVO_API_KEY") or "").strip() or None


def enabled():
    return brevo_key() is not None or settings() is not None


def backend():
    return "brevo-api" if brevo_key() else ("smtp" if settings() else "off")


def _parse_sender(raw):
    m = re.match(r'^\s*"?([^"<]*?)"?\s*<([^>]+)>\s*$', raw or "")
    if m:
        return {"name": m.group(1).strip() or "HACKFEST", "email": m.group(2).strip()}
    return {"name": "HACKFEST", "email": (raw or "").strip()}


def _send_brevo(key, to, subject, body, html, timeout):
    payload = {"sender": _parse_sender(os.environ.get("MAIL_FROM")), "to": [{"email": to}],
               "subject": subject, "textContent": body}
    if html:
        payload["htmlContent"] = html
    req = urllib.request.Request("https://api.brevo.com/v3/smtp/email", method="POST",
                                 data=json.dumps(payload).encode(),
                                 headers={"api-key": key, "content-type": "application/json",
                                          "accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # raises HTTPError on 4xx/5xx
        if r.status >= 300:
            raise OSError(f"Brevo API returned {r.status}")
    return True


def send(to, subject, body, html=None, timeout=20):
    """Send one email. Returns True when sent, False when mail isn't configured.
    Raises smtplib.SMTPException / OSError on a delivery failure."""
    key = brevo_key()
    if key:
        return _send_brevo(key, to, subject, body, html, timeout)
    s = settings()
    if not s:
        return False
    msg = EmailMessage()
    msg["From"] = s["sender"]
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    ctx = ssl.create_default_context()
    if s["port"] == 465:
        server = smtplib.SMTP_SSL(s["host"], s["port"], timeout=timeout, context=ctx)
    else:
        server = smtplib.SMTP(s["host"], s["port"], timeout=timeout)
        server.ehlo()
        server.starttls(context=ctx)
        server.ehlo()
    try:
        if s["user"]:
            server.login(s["user"], s["password"])
        server.send_message(msg)
    finally:
        try:
            server.quit()
        except Exception:  # pragma: no cover
            pass
    return True
