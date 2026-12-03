"""
test_email.py

Run with: python test_email.py   (from inside backend/api)

Email over real HTTP (fastapi.testclient): confirming an address, resetting a
forgotten password, security notices, and sending through SMTP. No mail
server is needed -- without GAZELENS_SMTP_HOST every message lands in the
outbox folder, which is where these tests read the links from; the SMTP path
is checked against a stand-in smtplib.

    1. Sign-up sends a confirmation link; it confirms once, then stops working.
    2. Resending is throttled, and a new link cancels the old one.
    3. Forgot password: same answer for unknown emails, a one-hour single-use
       link, a weak password doesn't use the link up, every session is signed
       out, and the address counts as confirmed.
    4. Changing the password sends a notice.
    5. Signing in with Google can't be pre-hijacked by someone who registered
       the same email with a password first.
    6. SMTP: STARTTLS + login + send; a mail outage doesn't raise.
"""

import os
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from email import message_from_bytes, policy
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

_TMP = Path(tempfile.mkdtemp(prefix="gazelens_email_test_"))
os.environ["FIXATION_DATABASE_URL"] = f"sqlite:///{(_TMP / 'test.db').as_posix()}"
os.environ["FIXATION_DATA_DIR"] = str(_TMP / "data")
os.environ["GAZELENS_LLM"] = "off"
os.environ["GAZELENS_PUBLIC_URL"] = "https://app.example.com/"
for _k in ("GAZELENS_SMTP_HOST", "GAZELENS_SMTP_USER", "GAZELENS_SMTP_PASSWORD"):
    os.environ.pop(_k, None)
os.environ.setdefault(
    "FIXATION_SECRET_KEY",
    "test-only-key-not-for-deployment-0123456789abcdef",
)

from fastapi.testclient import TestClient                          # noqa: E402

from api import auth_routes, mailer                                # noqa: E402
from api.db import SessionLocal                                    # noqa: E402
from api.google_auth import GoogleIdentity                         # noqa: E402
from api.main import app                                           # noqa: E402
from api.models import EmailToken                                  # noqa: E402

passed = 0
failed = 0


def check(label, condition):
    global passed, failed
    if condition:
        print(f"  PASS  {label}")
        passed += 1
    else:
        print(f"  FAIL  {label}")
        failed += 1


def outbox():
    """Every saved message, oldest first: [(to, subject, text)]."""
    folder = mailer.outbox_dir()
    out = []
    for path in sorted(folder.glob("*.eml")) if folder.is_dir() else []:
        msg = message_from_bytes(path.read_bytes(), policy=policy.default)
        out.append((msg["To"], msg["Subject"], msg.get_body(("plain",)).get_content()))
    return out


def mails_to(addr):
    return [m for m in outbox() if m[0] == addr]


def link_token(text, kind):
    m = re.search(rf"https://app\.example\.com/\?{kind}=([A-Za-z0-9_\-]+)", text)
    return m.group(1) if m else None


try:
    with TestClient(app) as client:
        def bearer(tok):
            return {"Authorization": f"Bearer {tok}"}

        # ==============================================================
        print("1. sign-up sends a confirmation link")
        r = client.post("/api/auth/signup", json={"email": "Ann@Example.com", "full_name": "Ann",
                                                  "password": "Correct-Horse-1"})
        ann = bearer(r.json()["access_token"])
        check("a new account starts unconfirmed", r.json()["user"]["email_verified"] is False)
        mails = mails_to("ann@example.com")
        check("one confirmation email was sent", len(mails) == 1 and "Confirm" in mails[0][1])
        token = link_token(mails[0][2], "verify")
        check("it links to the web app's public address", bool(token))
        check("it greets the person by name", "Hi Ann," in mails[0][2])
        with SessionLocal() as db:
            stored = [t.token_hash for t in db.query(EmailToken)]
        check("only a hash of the token is stored", token not in stored and len(stored[0]) == 64)

        r = client.post("/api/auth/verify-email", json={"token": token})
        check("the link confirms the address (no login needed)",
              r.status_code == 200 and r.json()["email_verified"] is True)
        check("/me now says confirmed", client.get("/api/auth/me", headers=ann).json()["email_verified"])
        check("the same link a second time -> 400",
              client.post("/api/auth/verify-email", json={"token": token}).status_code == 400)
        check("a made-up link -> 400",
              client.post("/api/auth/verify-email", json={"token": "x" * 43}).status_code == 400)
        r = client.post("/api/auth/verify-email/resend", headers=ann)
        check("resending to a confirmed account sends nothing",
              "already" in r.json()["message"] and len(mails_to("ann@example.com")) == 1)

        # ==============================================================
        print("\n2. resending is throttled; a new link cancels the old one")
        r = client.post("/api/auth/signup", json={"email": "ben@example.com", "full_name": "Ben",
                                                  "password": "Correct-Horse-1"})
        ben = bearer(r.json()["access_token"])
        first = link_token(mails_to("ben@example.com")[0][2], "verify")
        check("resending straight after sign-up -> 429",
              client.post("/api/auth/verify-email/resend", headers=ben).status_code == 429)
        with SessionLocal() as db:
            for t in db.query(EmailToken).filter(EmailToken.user.has(email="ben@example.com")):
                t.created_at = datetime.now(timezone.utc) - timedelta(minutes=5)
            db.commit()
        r = client.post("/api/auth/verify-email/resend", headers=ben)
        check("a minute later it sends a new link", r.status_code == 200
              and len(mails_to("ben@example.com")) == 2)
        second = link_token(mails_to("ben@example.com")[1][2], "verify")
        check("the older link no longer works",
              client.post("/api/auth/verify-email", json={"token": first}).status_code == 400)
        with SessionLocal() as db:
            tok = [t for t in db.query(EmailToken).filter(EmailToken.used_at.is_(None))
                   if t.user.email == "ben@example.com"][0]
            tok.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.commit()
        check("an expired link -> 400",
              client.post("/api/auth/verify-email", json={"token": second}).status_code == 400)

        # ==============================================================
        print("\n3. forgot password")
        r = client.post("/api/auth/forgot-password", json={"email": "nobody@example.com"})
        unknown_msg = r.json()["message"]
        check("an unknown email -> 202, and nothing is sent",
              r.status_code == 202 and not mails_to("nobody@example.com"))
        r = client.post("/api/auth/forgot-password", json={"email": "ANN@example.com"})
        check("a real account gets the same answer (no way to tell who has one)",
              r.status_code == 202 and r.json()["message"] == unknown_msg)
        reset_mail = [m for m in mails_to("ann@example.com") if "Reset" in m[1]]
        check("a reset email was sent", len(reset_mail) == 1)
        reset = link_token(reset_mail[0][2], "reset")
        check("with a reset link", bool(reset))

        r = client.post("/api/auth/reset-password", json={"token": reset, "new_password": "weakpass"})
        check("a weak new password -> 422", r.status_code == 422)
        time.sleep(1.1)      # tokens are second-granular
        r = client.post("/api/auth/reset-password", json={"token": reset, "new_password": "Fresh-Start-42"})
        check("...and didn't use the link up: a strong one -> 200 and signed in",
              r.status_code == 200 and r.json().get("access_token"))
        new_ann = bearer(r.json()["access_token"])
        check("every older session is signed out", client.get("/api/auth/me", headers=ann).status_code == 401)
        check("the new session works", client.get("/api/auth/me", headers=new_ann).status_code == 200)
        check("the old password no longer logs in",
              client.post("/api/auth/login", json={"email": "ann@example.com",
                                                   "password": "Correct-Horse-1"}).status_code == 401)
        check("the new one does",
              client.post("/api/auth/login", json={"email": "ann@example.com",
                                                   "password": "Fresh-Start-42"}).status_code == 200)
        check("the link works only once",
              client.post("/api/auth/reset-password",
                          json={"token": reset, "new_password": "Other-Start-43"}).status_code == 400)
        check("a 'password changed' notice was sent",
              any("was changed" in m[1] for m in mails_to("ann@example.com")))

        client.post("/api/auth/forgot-password", json={"email": "ben@example.com"})
        client.post("/api/auth/forgot-password", json={"email": "ben@example.com"})
        links = [link_token(m[2], "reset") for m in mails_to("ben@example.com") if "Reset" in m[1]]
        check("asking twice: only the newest link works",
              client.post("/api/auth/reset-password",
                          json={"token": links[0], "new_password": "Fresh-Start-42"}).status_code == 400)
        r = client.post("/api/auth/reset-password", json={"token": links[1], "new_password": "Fresh-Start-42"})
        check("a reset confirms the address (the link proved the inbox)",
              r.status_code == 200 and r.json()["user"]["email_verified"] is True)

        before = len(mails_to("ben@example.com"))
        for _ in range(3):
            r = client.post("/api/auth/forgot-password", json={"email": "ben@example.com"})
        check("past 3 an hour per address: still 202, but no more emails",
              r.status_code == 202 and len(mails_to("ben@example.com")) == before + 1)
        for _ in range(auth_routes.reset_ip_limiter.max_failures):
            client.post("/api/auth/forgot-password", json={"email": "x@example.com"})
        check("too many from one address -> 429",
              client.post("/api/auth/forgot-password", json={"email": "x@example.com"}).status_code == 429)

        # ==============================================================
        print("\n4. changing the password sends a notice")
        n = len(mails_to("ann@example.com"))
        r = client.post("/api/auth/me/password", headers=new_ann,
                        json={"current_password": "Fresh-Start-42", "new_password": "Third-Time-77"})
        check("change -> 200, and a notice is emailed",
              r.status_code == 200 and len(mails_to("ann@example.com")) == n + 1
              and "was changed" in mails_to("ann@example.com")[-1][1])

        # ==============================================================
        print("\n5. Google sign-in can't be pre-hijacked")
        os.environ["GOOGLE_CLIENT_ID"] = "test.apps.googleusercontent.com"
        _real_verify = auth_routes.verify_credential
        auth_routes.verify_credential = lambda cred: GoogleIdentity(
            sub="g-victim", email="victim@example.com", name="Victim")
        # The attacker registers the victim's address first (never confirmed).
        r = client.post("/api/auth/signup", json={"email": "victim@example.com", "full_name": "Mallory",
                                                  "password": "Attacker-Pass-1"})
        attacker = bearer(r.json()["access_token"])
        time.sleep(1.1)
        r = client.post("/api/auth/google", json={"credential": "x" * 40})
        check("the real owner signs in with Google -> 200", r.status_code == 200)
        check("their address now counts as confirmed", r.json()["user"]["email_verified"] is True)
        check("the attacker's password no longer works",
              client.post("/api/auth/login", json={"email": "victim@example.com",
                                                   "password": "Attacker-Pass-1"}).status_code == 401)
        check("the attacker's open session is signed out",
              client.get("/api/auth/me", headers=attacker).status_code == 401)
        # A confirmed password account keeps its password when Google is linked.
        auth_routes.verify_credential = lambda cred: GoogleIdentity(
            sub="g-ann", email="ann@example.com", name="Ann")
        client.post("/api/auth/google", json={"credential": "x" * 40})
        check("linking Google to a confirmed account keeps its password",
              client.post("/api/auth/login", json={"email": "ann@example.com",
                                                   "password": "Third-Time-77"}).status_code == 200)
        auth_routes.verify_credential = _real_verify
        os.environ.pop("GOOGLE_CLIENT_ID", None)

        check("/health says email isn't configured here",
              client.get("/health").json().get("email_configured") is False)

    # ==============================================================
    print("\n6. sending through SMTP")
    import smtplib
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            sent.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self, context=None):
            sent.append(("starttls",))

        def login(self, user, password):
            sent.append(("login", user, password))

        def send_message(self, msg):
            sent.append(("send", msg["To"], msg["Subject"], msg["From"]))

    _real_smtp = smtplib.SMTP
    smtplib.SMTP = FakeSMTP
    os.environ.update({"GAZELENS_SMTP_HOST": "smtp.example.com", "GAZELENS_SMTP_PORT": "587",
                       "GAZELENS_SMTP_USER": "apikey", "GAZELENS_SMTP_PASSWORD": "secret",
                       "GAZELENS_MAIL_FROM": "GazeLens <no-reply@example.com>"})
    try:
        before = len(outbox())
        ok = mailer.send_password_reset("zed@example.com", "Zed", "tok123")
        check("SMTP: connects, STARTTLS, logs in, sends",
              ok and [s[0] for s in sent] == ["connect", "starttls", "login", "send"])
        check("SMTP: right recipient and sender",
              sent[-1][1] == "zed@example.com" and "no-reply@example.com" in sent[-1][3])
        check("SMTP: nothing written to the outbox", len(outbox()) == before)

        class BrokenSMTP(FakeSMTP):
            def send_message(self, msg):
                raise smtplib.SMTPServerDisconnected("connection lost")
        smtplib.SMTP = BrokenSMTP
        check("a mail outage returns False instead of raising",
              mailer.send_email("zed@example.com", "hi", "body") is False)
    finally:
        smtplib.SMTP = _real_smtp
        for k in ("GAZELENS_SMTP_HOST", "GAZELENS_SMTP_PORT", "GAZELENS_SMTP_USER",
                  "GAZELENS_SMTP_PASSWORD", "GAZELENS_MAIL_FROM"):
            os.environ.pop(k, None)

finally:
    shutil.rmtree(_TMP, ignore_errors=True)

print(f"\n{'=' * 40}\n{passed} passed, {failed} failed\n{'=' * 40}")
if failed:
    raise SystemExit(1)
