"""
Outgoing email (password-reset links) over plain SMTP.

Works with any SMTP provider: Brevo (300 mails/day free), Resend, Mailgun, Amazon SES,
or a Gmail account with an App Password. Configure with:

    SMTP_HOST, SMTP_PORT (587 = STARTTLS, 465 = SSL), SMTP_USER, SMTP_PASS,
    MAIL_FROM ("HACKFEST '26 <no-reply@yourcollege.edu>")

When SMTP_HOST is empty, mail is disabled and send() returns False, so the app falls back
to the dev behaviour (SHOW_RESET_TOKEN shows the link on screen).
"""
import os
import smtplib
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


def enabled():
    return settings() is not None


def send(to, subject, body, html=None, timeout=20):
    """Send one email. Returns True when sent, False when mail isn't configured.
    Raises smtplib.SMTPException / OSError on a delivery failure."""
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
