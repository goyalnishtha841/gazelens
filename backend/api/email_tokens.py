"""
email_tokens.py

Single-use links sent by email: confirm an address, reset a password.

The raw token is 32 random bytes, URL-safe, and lives only in the email; the
database keeps its SHA-256 (models.EmailToken). A token works once, until it
expires, and issuing a new one for the same purpose cancels the older unused
ones -- so only the most recent "reset password" email works.
"""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.orm import Session as DBSession

from .models import EmailToken, TOKEN_RESET_PASSWORD, TOKEN_VERIFY_EMAIL, User

LIFETIME = {
    TOKEN_VERIFY_EMAIL: timedelta(hours=48),
    TOKEN_RESET_PASSWORD: timedelta(hours=1),
}


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)   # SQLite: naive UTC


def cancel(db: DBSession, user: User, purpose: str) -> None:
    """Mark every unused token of this purpose as used (no commit)."""
    now = _now()
    for tok in db.query(EmailToken).filter(EmailToken.user_id == user.id,
                                           EmailToken.purpose == purpose,
                                           EmailToken.used_at.is_(None)):
        tok.used_at = now


def issue(db: DBSession, user: User, purpose: str) -> str:
    """A fresh token for `user`; older unused ones for the purpose stop working."""
    cancel(db, user, purpose)
    raw = secrets.token_urlsafe(32)
    db.add(EmailToken(user_id=user.id, purpose=purpose, token_hash=_hash(raw),
                      expires_at=_now() + LIFETIME[purpose]))
    db.commit()
    return raw


def last_issued_at(db: DBSession, user: User, purpose: str) -> Optional[datetime]:
    tok = (db.query(EmailToken)
           .filter(EmailToken.user_id == user.id, EmailToken.purpose == purpose)
           .order_by(EmailToken.created_at.desc()).first())
    return _aware(tok.created_at) if tok else None


def consume(db: DBSession, raw: str, purpose: str) -> Optional[User]:
    """The token's user, marking it used -- or None if unknown, used or expired.
    The caller commits (together with whatever the token authorises)."""
    if not raw or len(raw) > 200:
        return None
    tok = db.query(EmailToken).filter(EmailToken.token_hash == _hash(raw),
                                      EmailToken.purpose == purpose).first()
    if tok is None or tok.used_at is not None or _aware(tok.expires_at) < _now():
        return None
    tok.used_at = _now()
    return tok.user


__all__ = ["issue", "consume", "cancel", "last_issued_at", "LIFETIME"]
