"""
models.py

The three tables the session layer needs: users, sessions, reports.

A note on the columns that are references rather than data:
`Session.calibration_session_id` points into backend/calibration's JSON store
and `Session.gaze_path` points at a JSONL file. Those modules own that data;
see db.py for why it isn't duplicated here.
"""

import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Index, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def _utcnow() -> datetime:
    # Timezone-aware throughout. Naive datetimes compare and serialise
    # ambiguously, and a pilot study that runs across a DST boundary would
    # otherwise produce sessions that appear to finish before they started.
    return datetime.now(timezone.utc)


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


# ----------------------------------------------------------------------
# session status vocabulary


STATUS_CREATED = "created"
STATUS_CALIBRATING = "calibrating"
STATUS_CALIBRATED = "calibrated"
STATUS_RECORDING = "recording"
STATUS_PROCESSING = "processing"
STATUS_COMPLETE = "complete"
STATUS_FAILED = "failed"

SESSION_STATUSES = (
    STATUS_CREATED,
    STATUS_CALIBRATING,
    STATUS_CALIBRATED,
    STATUS_RECORDING,
    STATUS_PROCESSING,
    STATUS_COMPLETE,
    STATUS_FAILED,
)

# Statuses from which no further work happens.
TERMINAL_STATUSES = (STATUS_COMPLETE, STATUS_FAILED)

MODE_TEST_UI = "test_ui"
MODE_URL = "url"
# A screenshot or mock-up the tester uploads, with boxes drawn by hand.
MODE_IMAGE = "image"
SESSION_MODES = (MODE_TEST_UI, MODE_URL, MODE_IMAGE)


# ----------------------------------------------------------------------


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(40), primary_key=True,
                                    default=lambda: _new_id("usr"))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    # Required at sign-up; nullable only because accounts made before it was
    # collected have none (the app then falls back to the email).
    full_name: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    # Google's stable account id ("sub"), set once the account has signed in
    # with Google. Accounts created through Google have no usable password:
    # their password_hash is "" and bcrypt can never match it.
    google_sub: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow)
    # Tokens issued before this moment are refused (deps.get_current_user).
    # Set on a password change, so every other signed-in device is signed
    # out; None means every unexpired token is still good.
    tokens_valid_after: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # When the owner proved they receive mail at `email` (a verification
    # link, a password-reset link, or Google, which verifies it itself).
    # None for accounts that haven't yet.
    email_verified_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    sessions: Mapped[list["Session"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    email_tokens: Mapped[list["EmailToken"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )

    @property
    def has_google(self) -> bool:
        return bool(self.google_sub)

    @property
    def has_password(self) -> bool:
        return bool(self.password_hash)

    @property
    def email_verified(self) -> bool:
        return self.email_verified_at is not None


class Session(Base):
    """One participant sitting: calibrate, record, analyse, report."""

    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(40), primary_key=True,
                                    default=lambda: _new_id("ses"))
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )

    mode: Mapped[str] = mapped_column(String(16), default=MODE_TEST_UI)
    ui_page: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    target_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    label: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    status: Mapped[str] = mapped_column(String(24), default=STATUS_CREATED, index=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # References into the modules that own this data -- not copies.
    calibration_session_id: Mapped[Optional[str]] = mapped_column(
        String(40), nullable=True
    )
    gaze_model_trained: Mapped[bool] = mapped_column(default=False)
    gaze_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    gaze_point_count: Mapped[int] = mapped_column(default=0)

    # The element layout this session was recorded against, kept so a report
    # can be re-derived later even if the test UI or the page changes.
    element_layout: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    layout_is_placeholder: Mapped[bool] = mapped_column(default=False)
    # For mode="url": what backend/render detected, how much of it was guessed,
    # and where the screenshot went. Kept so a reader can audit which elements
    # the agents' findings were actually about.
    capture_meta: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    # Notes the tester typed during the recording: [{"text", "at_ms"}], oldest
    # first. Saved as they are typed (POST /notes) so a crash or a closed tab
    # doesn't lose them, and copied into the report when it is built.
    notes: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, index=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # When the current /finalize run began. The analysis is an in-process
    # BackgroundTask, so a worker crash or restart leaves nothing behind to
    # mark it failed; this is what lets a read tell "still running" from
    # "nobody is working on this any more" (session_routes.expire_if_stale).
    processing_started_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    user: Mapped["User"] = relationship(back_populates="sessions")
    report: Mapped[Optional["Report"]] = relationship(
        back_populates="session", cascade="all, delete-orphan", uselist=False
    )

    # The dashboard's default query is "my sessions, newest first"; without
    # this it degrades to a scan once a participant has a few hundred.
    __table_args__ = (
        Index("ix_sessions_user_created", "user_id", "created_at"),
    )

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES


class Report(Base):
    """The agent chain's output for one session, plus rendered artefacts."""

    __tablename__ = "reports"

    id: Mapped[str] = mapped_column(String(40), primary_key=True,
                                    default=lambda: _new_id("rep"))
    session_id: Mapped[str] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), unique=True, index=True
    )

    # Stored verbatim, exactly as orchestrator.run_pipeline() returned it.
    # Reshaping it here would mean the API and the agents could drift, and
    # backend/reports already consumes this exact shape.
    pipeline_result: Mapped[dict] = mapped_column(JSON)
    # SessionMetrics as produced by backend/attribution, kept so a report can
    # be explained ("dwell was 2%") without re-running the gaze pipeline.
    metrics: Mapped[dict] = mapped_column(JSON)

    html_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    pdf_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    heatmap_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    scanpath_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    pdf_backend: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow)

    session: Mapped["Session"] = relationship(back_populates="report")


TOKEN_VERIFY_EMAIL = "verify_email"
TOKEN_RESET_PASSWORD = "reset_password"


class EmailToken(Base):
    """A single-use link sent by email (verify the address, reset the password).

    Only a SHA-256 of the token is stored: the raw token exists in the email
    alone, so someone who reads the database can't use pending links.
    """

    __tablename__ = "email_tokens"

    id: Mapped[str] = mapped_column(String(40), primary_key=True,
                                    default=lambda: _new_id("tok"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    purpose: Mapped[str] = mapped_column(String(32))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User"] = relationship(back_populates="email_tokens")


__all__ = [
    "User",
    "EmailToken",
    "TOKEN_VERIFY_EMAIL",
    "TOKEN_RESET_PASSWORD",
    "Session",
    "Report",
    "SESSION_STATUSES",
    "SESSION_MODES",
    "TERMINAL_STATUSES",
    "STATUS_CREATED",
    "STATUS_CALIBRATING",
    "STATUS_CALIBRATED",
    "STATUS_RECORDING",
    "STATUS_PROCESSING",
    "STATUS_COMPLETE",
    "STATUS_FAILED",
    "MODE_TEST_UI",
    "MODE_URL",
    "MODE_IMAGE",
]
