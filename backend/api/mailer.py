"""
mailer.py

Sending email: account verification, password reset, security notices.

Any provider that speaks SMTP works (Gmail, Brevo, SendGrid, Resend, Mailgun,
Postmark, Amazon SES, ...). Configure with environment variables:

    GAZELENS_SMTP_HOST       e.g. smtp.gmail.com, smtp-relay.brevo.com
    GAZELENS_SMTP_PORT       587 (STARTTLS, default) or 465 (implicit TLS)
    GAZELENS_SMTP_USER       login for the SMTP server
    GAZELENS_SMTP_PASSWORD   its password / API key
    GAZELENS_SMTP_TLS        "starttls" (default), "ssl", or "none"
    GAZELENS_MAIL_FROM       sender, e.g. "GazeLens <no-reply@yourdomain.com>"
    GAZELENS_PUBLIC_URL      the web app's address, used in links
                             (default http://localhost:5180)

Without GAZELENS_SMTP_HOST nothing leaves the machine: each message is written
to <DATA_DIR>/outbox/ as an .eml file and its links are logged, so sign-up and
password reset can still be tried locally. In production that means nobody
gets their email, so /health reports email_configured and startup warns.
"""

import logging
import os
import smtplib
import ssl
import time
import uuid
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from typing import Optional

from . import db as _db

log = logging.getLogger("gazelens.mail")


def smtp_configured() -> bool:
    return bool(os.environ.get("GAZELENS_SMTP_HOST"))


def public_url() -> str:
    return os.environ.get("GAZELENS_PUBLIC_URL", "http://localhost:5180").rstrip("/")


def _sender() -> str:
    return os.environ.get("GAZELENS_MAIL_FROM") or os.environ.get("GAZELENS_SMTP_USER") \
        or "GazeLens <no-reply@localhost>"


def _build(to: str, subject: str, text: str, html: Optional[str]) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = _sender()
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid(domain="gazelens")
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    return msg


def _send_smtp(msg: EmailMessage) -> None:
    host = os.environ["GAZELENS_SMTP_HOST"]
    port = int(os.environ.get("GAZELENS_SMTP_PORT", "587"))
    user = os.environ.get("GAZELENS_SMTP_USER")
    password = os.environ.get("GAZELENS_SMTP_PASSWORD")
    mode = os.environ.get("GAZELENS_SMTP_TLS", "ssl" if port == 465 else "starttls").lower()
    context = ssl.create_default_context()
    if mode == "ssl":
        server = smtplib.SMTP_SSL(host, port, context=context, timeout=20)
    else:
        server = smtplib.SMTP(host, port, timeout=20)
    with server:
        if mode == "starttls":
            server.starttls(context=context)
        if user:
            server.login(user, password or "")
        server.send_message(msg)


def outbox_dir() -> Path:
    return Path(_db.DATA_DIR) / "outbox"


def _save_to_outbox(msg: EmailMessage) -> Path:
    folder = outbox_dir()
    folder.mkdir(parents=True, exist_ok=True)
    # nanoseconds first, so a sorted listing is in sending order
    path = folder / f"{time.time_ns()}_{uuid.uuid4().hex[:8]}.eml"
    path.write_bytes(bytes(msg))
    return path


def send_email(to: str, subject: str, text: str, html: Optional[str] = None) -> bool:
    """Send one message. Never raises: a mail outage must not fail sign-up or
    leak whether an account exists. True if it was handed off (or saved)."""
    msg = _build(to, subject, text, html)
    if not smtp_configured():
        path = _save_to_outbox(msg)
        log.warning("email not sent (no GAZELENS_SMTP_HOST); saved to %s\n  To: %s\n  %s\n%s",
                    path, to, subject, text)
        return True
    try:
        _send_smtp(msg)
        return True
    except Exception as exc:            # noqa: BLE001
        log.error("could not send email to %s (%s): %s: %s", to, subject, type(exc).__name__, exc)
        return False


# ----------------------------------------------------------------------
# The messages. Plain text first (it is what spam filters and screen readers
# trust most), with a simple HTML version alongside.


def _html(heading: str, body: str, link: Optional[str] = None, button: str = "") -> str:
    from html import escape
    btn = (f'<p style="margin:28px 0"><a href="{escape(link)}" style="background:#DBA12C;'
           f'color:#1D1816;padding:12px 22px;border-radius:999px;text-decoration:none;'
           f'font-weight:600">{escape(button)}</a></p>'
           f'<p style="color:#667;font-size:13px">Or paste this link into your browser:<br>'
           f'{escape(link)}</p>') if link else ""
    paragraphs = "".join(f'<p style="line-height:1.55">{escape(p)}</p>' for p in body.split("\n\n"))
    return (f'<div style="font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;'
            f'max-width:520px;margin:auto;color:#1b1f24"><h2>{escape(heading)}</h2>'
            f'{paragraphs}{btn}<p style="color:#889;font-size:12px;margin-top:32px">GazeLens</p></div>')


def send_verification(to: str, name: Optional[str], token: str) -> bool:
    link = f"{public_url()}/?verify={token}"
    hello = f"Hi {name}," if name else "Hi,"
    body = (f"{hello}\n\nPlease confirm that this is your email address for GazeLens. "
            f"The link works for 48 hours.\n\nIf you didn't create a GazeLens account, "
            f"you can ignore this email.")
    return send_email(to, "Confirm your email for GazeLens",
                      f"{body}\n\nConfirm your email: {link}\n",
                      _html("Confirm your email", body, link, "Confirm email"))


def send_password_reset(to: str, name: Optional[str], token: str) -> bool:
    link = f"{public_url()}/?reset={token}"
    hello = f"Hi {name}," if name else "Hi,"
    body = (f"{hello}\n\nSomeone (hopefully you) asked to reset the password for your "
            f"GazeLens account. The link works once, for the next hour.\n\nIf you didn't "
            f"ask for this, ignore this email: your password stays the same.")
    return send_email(to, "Reset your GazeLens password",
                      f"{body}\n\nChoose a new password: {link}\n",
                      _html("Reset your password", body, link, "Choose a new password"))


def send_password_changed(to: str, name: Optional[str]) -> bool:
    hello = f"Hi {name}," if name else "Hi,"
    body = (f"{hello}\n\nThe password for your GazeLens account was just changed, and "
            f"every other device was signed out.\n\nIf this wasn't you, reset your "
            f"password now from the sign-in page (\"Forgot password?\").")
    return send_email(to, "Your GazeLens password was changed",
                      f"{body}\n\n{public_url()}\n", _html("Your password was changed", body))


__all__ = [
    "smtp_configured",
    "public_url",
    "send_email",
    "send_verification",
    "send_password_reset",
    "send_password_changed",
    "outbox_dir",
]
