"""
auth_routes.py

    POST /api/auth/signup    create an account, returns a token
    POST /api/auth/login     exchange credentials for a token
    POST /api/auth/google    sign in or sign up with a Google ID token
    GET  /api/auth/config    which sign-in options this server offers
    GET  /api/auth/me        the current user
    PATCH /api/auth/me       change the display name
    POST /api/auth/me/password   change (or, for a Google account, set) the password
    DELETE /api/auth/me      delete the account and every piece of its data
    POST /api/auth/verify-email          confirm the address (token from the email)
    POST /api/auth/verify-email/resend   send the confirmation email again
    POST /api/auth/forgot-password       email a password-reset link
    POST /api/auth/reset-password        set a new password with that link

Real bcrypt hashes and real JWTs. The README described this as already built,
but it had never been pushed -- see CONTRACT.md.
"""

from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session as DBSession

from . import email_tokens, mailer

from .captures import delete_user_previews
from .cleanup import remove_calibration, remove_session_files
from .db import get_db
from .deps import get_current_user, owned_calibration_ids
from .models import STATUS_PROCESSING, TOKEN_RESET_PASSWORD, TOKEN_VERIFY_EMAIL, User
from .google_auth import GoogleTokenError, client_id as google_client_id, verify_credential
from .ratelimit import FailureLimiter, MAX_FAILURES, WINDOW_SECONDS, login_rate_limit
from .schemas import (
    AuthConfigResponse,
    ChangePasswordRequest,
    DeleteAccountRequest,
    ForgotPasswordRequest,
    GoogleLoginRequest,
    LoginRequest,
    MessageResponse,
    ResetPasswordRequest,
    SignupRequest,
    VerifyEmailRequest,
    TokenResponse,
    UpdateProfileRequest,
    UserResponse,
)
from .security import (
    PasswordError,
    create_access_token,
    hash_password,
    validate_new_password,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _after_response(background, fn, *args) -> None:
    """Send an email once the response is out (FastAPI injects `background`);
    called directly, as the tests do, it runs straight away."""
    if background is None:
        fn(*args)
    else:
        background.add_task(fn, *args)


def _normalise_email(email: str) -> str:
    # Stored lowercase so Alice@x.com and alice@x.com can't become two
    # accounts that each think they own the other's sessions.
    return email.strip().lower()


@router.post("/signup", response_model=TokenResponse,
             status_code=status.HTTP_201_CREATED)
def signup(payload: SignupRequest, db: DBSession = Depends(get_db),
           background: BackgroundTasks = None) -> TokenResponse:
    email = _normalise_email(payload.email)

    if db.query(User).filter(User.email == email).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="an account with that email already exists",
        )

    try:
        validate_new_password(payload.password, email)
        password_hash = hash_password(payload.password)
    except PasswordError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    user = User(email=email, full_name=payload.full_name, password_hash=password_hash)
    db.add(user)
    db.commit()
    db.refresh(user)
    # After the response: a slow mail server must not hold up sign-up.
    token = email_tokens.issue(db, user, TOKEN_VERIFY_EMAIL)
    _after_response(background, mailer.send_verification, user.email, user.full_name, token)

    return TokenResponse(
        access_token=create_access_token(user.id),
        user=UserResponse.model_validate(user),
    )


@router.post("/login", response_model=TokenResponse,
             dependencies=[Depends(login_rate_limit)])
def login(payload: LoginRequest, db: DBSession = Depends(get_db)) -> TokenResponse:
    email = _normalise_email(payload.email)
    user = db.query(User).filter(User.email == email).first()

    # One message and one code for both "no such account" and "wrong
    # password". Distinguishing them turns this endpoint into a way to
    # enumerate which emails have accounts.
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return TokenResponse(
        access_token=create_access_token(user.id),
        user=UserResponse.model_validate(user),
    )


@router.get("/config", response_model=AuthConfigResponse)
async def auth_config() -> AuthConfigResponse:
    # The client id is public by design (it is in every page that shows the
    # button); serving it here means the web app needs no rebuild to enable it.
    return AuthConfigResponse(google_client_id=google_client_id())


@router.post("/google", response_model=TokenResponse,
             dependencies=[Depends(login_rate_limit)])
def google_login(payload: GoogleLoginRequest, db: DBSession = Depends(get_db)) -> TokenResponse:
    """Sign in, or create an account, with a Google ID token.

    One button for both: an unknown Google account becomes a new GazeLens
    account (named from the Google profile); a known one signs in. An
    existing password account with the same email is linked rather than
    duplicated -- Google has verified the person owns that address, which is
    the same proof a password reset email would give.

    A plain `def`: verification may fetch Google's signing keys over the
    network, so it runs in the threadpool, off the event loop.
    """
    if not google_client_id():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Google sign-in is not enabled on this server")
    try:
        identity = verify_credential(payload.credential)
    except GoogleTokenError as exc:
        # 401 so a stream of forged tokens counts against the login limiter.
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc),
                            headers={"WWW-Authenticate": "Bearer"}) from exc

    user = db.query(User).filter(User.google_sub == identity.sub).first()
    if user is None:
        user = db.query(User).filter(User.email == identity.email).first()
        if user is not None and user.google_sub and user.google_sub != identity.sub:
            # That email already belongs to a different Google account.
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail="this email is linked to another Google account")
    if user is None:
        user = User(email=identity.email, full_name=identity.name or identity.email.split("@")[0],
                    google_sub=identity.sub, password_hash="")
        db.add(user)
    else:
        if not user.google_sub and not user.email_verified and user.password_hash:
            # Linking Google to a password account nobody ever proved owns this
            # inbox. Whoever made it may not be this person (someone can sign
            # up with another's address and wait for them to use Google), so
            # their password -- and any session it opened -- stops working.
            user.password_hash = ""
            user.tokens_valid_after = datetime.now(timezone.utc).replace(microsecond=0)
        user.google_sub = identity.sub
        if not user.full_name and identity.name:
            user.full_name = identity.name
    if user.email_verified_at is None:
        user.email_verified_at = datetime.now(timezone.utc)     # Google verified it
    db.commit()
    db.refresh(user)

    return TokenResponse(
        access_token=create_access_token(user.id),
        user=UserResponse.model_validate(user),
    )


@router.get("/me", response_model=UserResponse)
async def me(user: User = Depends(get_current_user)) -> UserResponse:
    return UserResponse.model_validate(user)


@router.patch("/me", response_model=UserResponse)
def update_me(
    payload: UpdateProfileRequest,
    user: User = Depends(get_current_user),
    db: DBSession = Depends(get_db),
) -> UserResponse:
    user.full_name = payload.full_name
    db.commit()
    db.refresh(user)
    return UserResponse.model_validate(user)


# Wrong passwords on the account routes, per ACCOUNT (not per IP): these are
# reached with a valid token, so the threat is someone holding a stolen or
# unattended session trying to guess the password to lock the owner out or
# wipe their data. Same budget as login.
account_limiter = FailureLimiter(MAX_FAILURES, WINDOW_SECONDS)


def _confirm_password(user: User, password: str | None) -> None:
    """Check the current password, throttled. 403, not 401, when it's wrong:
    the session itself is valid, and a 401 would sign the web app out."""
    key = user.id
    wait = account_limiter.retry_after(key)
    if wait:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="too many wrong passwords; try again later",
            headers={"Retry-After": str(wait)},
        )
    if not password or not verify_password(password, user.password_hash):
        account_limiter.record_failure(key)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="your current password is incorrect")
    account_limiter.reset(key)


@router.post("/me/password", response_model=TokenResponse)
def change_password(
    payload: ChangePasswordRequest,
    background: BackgroundTasks,
    user: User = Depends(get_current_user),
    db: DBSession = Depends(get_db),
) -> TokenResponse:
    """Change the password and sign out every other device.

    Returns a fresh token for this device: every token issued before now,
    including the one that made this request, stops working.
    """
    if user.has_password:
        _confirm_password(user, payload.current_password)
    try:
        validate_new_password(payload.new_password, user.email)
    except PasswordError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    if user.has_password and verify_password(payload.new_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="the new password must be different from the current one",
        )

    user.password_hash = hash_password(payload.new_password)
    # Whole seconds, to line up with the JWT iat of the token issued below.
    user.tokens_valid_after = datetime.now(timezone.utc).replace(microsecond=0)
    email_tokens.cancel(db, user, TOKEN_RESET_PASSWORD)
    db.commit()
    db.refresh(user)
    _after_response(background, mailer.send_password_changed, user.email, user.full_name)
    return TokenResponse(
        access_token=create_access_token(user.id),
        user=UserResponse.model_validate(user),
    )


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
def delete_me(
    payload: DeleteAccountRequest,
    user: User = Depends(get_current_user),
    db: DBSession = Depends(get_db),
) -> None:
    """Delete the account and everything it owns, on disk as well as in the DB:
    every test (gaze, report files, page screenshots), every calibration and
    gaze model, and any unused website previews. Not reversible.

    Confirmed with the password, or for an account without one (made with
    Google) by typing its email address.
    """
    if user.has_password:
        _confirm_password(user, payload.password)
    elif (payload.confirm_email or "").strip().lower() != user.email.lower():
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="type your email address exactly to confirm")

    if any(s.status == STATUS_PROCESSING for s in user.sessions):
        # A report being built would write its files back after they were
        # removed (session_routes.delete_session refuses for the same reason).
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="a report is still being built; try again once it finishes",
        )

    # Before the rows go: legacy calibrations are found through the sessions.
    calibration_ids = owned_calibration_ids(user, db)
    for session in user.sessions:
        remove_session_files(session)
    for calibration_id in calibration_ids:
        remove_calibration(calibration_id)
    delete_user_previews(user.id)

    db.delete(user)             # sessions and reports cascade
    db.commit()


# ----------------------------------------------------------------------
# Email: confirming the address, and resetting a forgotten password.

# Resends per account, and reset requests per address and per client IP --
# each sends an email, so unthrottled they would let anyone flood an inbox.
RESEND_COOLDOWN_SECONDS = 60
resend_limiter = FailureLimiter(5, 3600)
reset_email_limiter = FailureLimiter(3, 3600)
reset_ip_limiter = FailureLimiter(10, 3600)

_RESET_SENT = ("If an account exists for that email, we've sent a link to reset its "
               "password. Check your inbox (and spam folder).")


@router.post("/verify-email", response_model=UserResponse)
def verify_email(payload: VerifyEmailRequest, db: DBSession = Depends(get_db)) -> UserResponse:
    """Confirm the address from the emailed link. No login needed: the link
    may be opened on a phone or in another browser."""
    user = email_tokens.consume(db, payload.token, TOKEN_VERIFY_EMAIL)
    if user is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="this link has expired or was already used; "
                                   "sign in and send a new one")
    if user.email_verified_at is None:
        user.email_verified_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(user)
    return UserResponse.model_validate(user)


@router.post("/verify-email/resend", response_model=MessageResponse)
def resend_verification(
    background: BackgroundTasks,
    user: User = Depends(get_current_user),
    db: DBSession = Depends(get_db),
) -> MessageResponse:
    if user.email_verified:
        return MessageResponse(message="your email is already confirmed")
    last = email_tokens.last_issued_at(db, user, TOKEN_VERIFY_EMAIL)
    if last and (datetime.now(timezone.utc) - last).total_seconds() < RESEND_COOLDOWN_SECONDS:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail="we just sent one; wait a minute before asking again",
                            headers={"Retry-After": str(RESEND_COOLDOWN_SECONDS)})
    wait = resend_limiter.retry_after(user.id)
    if wait:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail="too many emails sent; try again later",
                            headers={"Retry-After": str(wait)})
    resend_limiter.record_failure(user.id)
    token = email_tokens.issue(db, user, TOKEN_VERIFY_EMAIL)
    _after_response(background, mailer.send_verification, user.email, user.full_name, token)
    return MessageResponse(message=f"we've sent a new link to {user.email}")


@router.post("/forgot-password", response_model=MessageResponse,
             status_code=status.HTTP_202_ACCEPTED)
def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    background: BackgroundTasks,
    db: DBSession = Depends(get_db),
) -> MessageResponse:
    """Email a reset link. The same answer whether or not the account exists,
    so this can't be used to find out who has one."""
    ip = request.client.host if request.client else "unknown"
    wait = reset_ip_limiter.retry_after(ip)
    if wait:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail="too many requests; try again later",
                            headers={"Retry-After": str(wait)})
    reset_ip_limiter.record_failure(ip)

    email = _normalise_email(payload.email)
    user = db.query(User).filter(User.email == email).first()
    # Over the per-address limit: quietly send nothing (a different answer
    # would reveal that the account exists).
    if user is not None and not reset_email_limiter.retry_after(email):
        reset_email_limiter.record_failure(email)
        token = email_tokens.issue(db, user, TOKEN_RESET_PASSWORD)
        _after_response(background, mailer.send_password_reset, user.email, user.full_name, token)
    return MessageResponse(message=_RESET_SENT)


@router.post("/reset-password", response_model=TokenResponse)
def reset_password(
    payload: ResetPasswordRequest,
    background: BackgroundTasks,
    db: DBSession = Depends(get_db),
) -> TokenResponse:
    """Set a new password with the emailed link, and sign in.

    Every existing session is signed out (whoever forgot or lost the password
    may not be the only one holding one), and the address counts as
    confirmed: the link proved its owner reads that inbox.
    """
    user = email_tokens.consume(db, payload.token, TOKEN_RESET_PASSWORD)
    if user is None:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="this reset link has expired or was already used; "
                                   "ask for a new one")
    try:
        validate_new_password(payload.new_password, user.email)
    except PasswordError as exc:
        db.rollback()       # a too-weak password must not use up the link
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    user.password_hash = hash_password(payload.new_password)
    user.tokens_valid_after = datetime.now(timezone.utc).replace(microsecond=0)
    if user.email_verified_at is None:
        user.email_verified_at = datetime.now(timezone.utc)
    email_tokens.cancel(db, user, TOKEN_RESET_PASSWORD)
    db.commit()
    db.refresh(user)
    account_limiter.reset(user.id)
    _after_response(background, mailer.send_password_changed, user.email, user.full_name)
    return TokenResponse(
        access_token=create_access_token(user.id),
        user=UserResponse.model_validate(user),
    )


__all__ = ["router"]
