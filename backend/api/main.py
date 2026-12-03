"""
main.py

The GazeLens API (built on the GazeUX-Agent framework).

    cd backend
    uvicorn api.main:app --reload --port 8000
    # docs at http://localhost:8000/docs

NOTE ON THE RUN COMMAND: this is `cd backend && uvicorn api.main:app`, not
`cd backend/api && uvicorn main:app`. backend/api is a package now, and it has
to be, because several backend packages define a schemas.py -- running from
inside the directory would put api/schemas.py on sys.path where it can shadow
attribution's or gaze_estimation's. Same reason backend/cv and
backend/calibration use relative imports.

WHAT THIS APP IS
----------------
The README described a backend/api with signup/login/JWT as already built and
tested. That code was never pushed to origin/main -- this file started as a
placeholder that mounted the calibration router so it could be exercised at
all. It now carries the real thing: users, JWT auth, sessions, and the
orchestration that runs the whole pipeline. See CONTRACT.md.

Mounted routers:
    /api/auth           users, login, JWT
    /api/sessions       session lifecycle + reports  (auth required)
    /api/calibration    calibration data collection
    /api/gaze           per-session gaze model training + inference
    /api/attribution    gaze stream -> UI metrics
    /api/render         arbitrary-URL screenshot + element detection
"""

import logging
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

# backend/ on the path so the sibling packages (calibration, gaze_estimation,
# attribution) import by their own names regardless of where uvicorn started.
_BACKEND = str(Path(__file__).resolve().parent.parent)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

_TEST_UIS_DIR = Path(_BACKEND).parent / "test_uis"

from attribution import router as attribution_router          # noqa: E402
from calibration import router as calibration_router          # noqa: E402
from gaze_estimation import router as gaze_router             # noqa: E402
from render import router as render_router                    # noqa: E402

from .auth_routes import router as auth_router                # noqa: E402
from .admin_routes import router as admin_router                  # noqa: E402
from .db import SessionLocal, init_db                         # noqa: E402
from .session_routes import recover_interrupted_sessions      # noqa: E402
from .session_routes import router as session_router          # noqa: E402

@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Idempotent create_all. Fine at this scale; see db.init_db for why there
    # is no migration tool yet and when to add one.
    #
    # lifespan rather than @app.on_event("startup"): on_event is deprecated in
    # this FastAPI version and emits a DeprecationWarning on import.
    init_db()
    # Any session still "processing" was abandoned by the previous process:
    # its BackgroundTask died with it. Fail them so their report pages stop
    # spinning and offer a retry. See session_routes' module docstring.
    with SessionLocal() as session:
        recover_interrupted_sessions(session)
    from .mailer import smtp_configured
    if os.environ.get("GAZELENS_ENV") == "production" and not smtp_configured():
        # Not fatal (the app works), but nobody can confirm their email or
        # reset a forgotten password until it is set.
        logging.getLogger("gazelens").warning(
            "GAZELENS_SMTP_HOST is not set: verification and password-reset "
            "emails are only saved to the server's outbox folder, not sent.")
    yield


app = FastAPI(
    title="GazeLens API",
    description="Webcam gaze estimation and multi-agent UX evaluation.",
    version="1.0.0",
    lifespan=lifespan,
)

# Browser origins allowed to call the API cross-origin. Only needed when the
# frontend is served from a different origin than the API (e.g. Vercel ->
# Hugging Face Spaces); the Vite dev proxy is same-origin and never hits CORS.
# Comma-separated; defaults to the local Vite dev server.
_DEV_ORIGINS = "http://localhost:5180,http://127.0.0.1:5180,http://localhost:5173"
CORS_ORIGINS = [
    o.strip().rstrip("/")
    for o in os.environ.get("GAZELENS_CORS_ORIGINS", _DEV_ORIGINS).split(",")
    if o.strip()
]

# Optional regex on top, for origins that can't be listed ahead of time --
# e.g. Vercel preview deployments: ^https://gazelens(-[a-z0-9-]+)?\.vercel\.app$
CORS_ORIGIN_REGEX = os.environ.get("GAZELENS_CORS_ORIGIN_REGEX") or None

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_origin_regex=CORS_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(session_router)
app.include_router(calibration_router)
app.include_router(gaze_router)
app.include_router(attribution_router)
app.include_router(render_router)

# The real test_ui pages (test_uis/<page>/index.html), served so the live
# session UI can iframe the actual page instead of a generic skeleton. Static
# only -- no auth, same as any other asset -- and mounted last so it can
# never shadow an /api/* route above it.
if _TEST_UIS_DIR.is_dir():
    app.mount("/test-uis", StaticFiles(directory=str(_TEST_UIS_DIR)), name="test-uis")


@app.get("/health", tags=["health"])
async def health() -> dict:
    """Liveness, plus whether live capture can actually run on this machine.

    cv_available is False on a clean clone (models/*.pt is gitignored).
    Surfacing it here beats finding out from a 500 on the first frame.
    """
    import cv

    from .db import DATABASE_URL
    from .mailer import smtp_configured

    return {
        "status": "ok",
        "cv_available": cv.get_pipeline().available,
        "weights_path": str(cv.DEFAULT_WEIGHTS),
        "weights_present": cv.DEFAULT_WEIGHTS.exists(),
        "database": DATABASE_URL.split("///")[-1],
        # False: verification / password-reset emails go to the outbox folder only.
        "email_configured": smtp_configured(),
        # Which AI writes report text and runs the investigator; null = rules only.
        "ai": _ai_status(),
    }


def _ai_status():
    from .pipeline import _agents_orchestrator

    # Loading the orchestrator puts the agents' llm_client in sys.modules.
    llm = sys.modules.get("llm_client") or _agents_orchestrator().llm_client
    provider = llm.provider_name()
    return {"provider": provider, "model": llm.model_name()} if provider else None
