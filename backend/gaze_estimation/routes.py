"""
routes.py

FastAPI router for gaze estimation.

    POST   /api/gaze/models/{session_id}/train       fit from calibration data
    GET    /api/gaze/models/{session_id}             model info + held-out error
    GET    /api/gaze/models                          list trained models
    DELETE /api/gaze/models/{session_id}             discard
    POST   /api/gaze/models/{session_id}/estimate    one frame -> one GazePoint
    POST   /api/gaze/models/{session_id}/estimate/batch   a burst of frames
    POST   /api/gaze/models/{session_id}/validate    frames at a NEW dot -> error
    POST   /api/gaze/models/{session_id}/position-check   moved since calibrating?

Thin, same as backend/calibration/routes.py: validate, delegate, respond.

Note on the estimate endpoints: they take PUPIL COORDINATES, not frames.
This module never touches webcam data -- backend/cv turns frames into pupil
positions, and this turns pupil positions into screen positions. For a real
live session the two are better composed in-process (see estimator.
estimate_frame_result) than over HTTP; these endpoints exist so the flow is
callable from the frontend and testable in isolation.

Auth: every route needs a logged-in user, and a model is visible only to the
owner of the calibration session it was trained from (models are keyed by
that id) -- anyone else gets 404, exactly as for a model that doesn't exist.
See api/deps.owned_calibration.
"""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session as DBSession

from api.deps import get_current_user, get_db, owned_calibration, owned_calibration_ids
from api.models import User
from calibration.storage import SessionNotFound

from .estimator import clear_estimator, get_estimator, position_check
from .features import InsufficientCalibrationData
from .schemas import (
    EstimateBatchRequest,
    EstimateBatchResponse,
    EstimateRequest,
    EstimateResponse,
    GazePointModel,
    ModelSummary,
    PositionCheckRequest,
    PositionCheckResponse,
    TrainRequest,
    TrainResponse,
    ValidateRequest,
    ValidateResponse,
)
from .training import (
    POOR_FIT_PX_FRACTION,
    delete_model,
    has_model,
    list_models,
    load_model,
    save_model,
    train_session,
    validation_frames_path_for,
)
from .validation import VALIDATION_KEY, record_point, score_point


def _append_validation_frames(session_id, payload, frames, points) -> None:
    """Keep every check frame's features and prediction, one JSON per line."""
    import json
    import uuid

    path = validation_frames_path_for(session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    # one id per request, so a dot redone straight away stays separable
    attempt = uuid.uuid4().hex[:12]
    with path.open("a", encoding="utf-8") as fh:
        for fr, pt in zip(frames, points, strict=False):
            fh.write(json.dumps({
                "attempt": attempt,
                "point_index": payload.point_index,
                "target_x": payload.target_x,
                "target_y": payload.target_y,
                "timestamp": fr.timestamp,
                "note": fr.note,
                "pupils": {s: {"x_eye": p.x_eye, "y_eye": p.y_eye}
                           for s, p in fr.pupils.items()},
                "head_proxy": fr.head_proxy,
                "predicted": pt.to_dict(),
            }) + "\n")

router = APIRouter(
    prefix="/api/gaze",
    tags=["gaze estimation"],
    dependencies=[Depends(get_current_user)],
)


def _owned(session_id: str, user: User, db: DBSession) -> None:
    """404 unless `user` owns the calibration this model is (or would be) trained from."""
    try:
        owned_calibration(session_id, user, db)
    except HTTPException as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"no trained gaze model for session {session_id!r}",
        ) from exc


def _estimator(session_id: str, smoothing: float = 0.0):
    try:
        return get_estimator(session_id, smoothing=smoothing)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"no trained gaze model for session {session_id!r}. "
                f"POST /api/gaze/models/{session_id}/train first."
            ),
        ) from exc


def _to_pupil(p):
    return (p.x, p.y) if p is not None else None


# ----------------------------------------------------------------------


@router.post("/models/{session_id}/train", response_model=TrainResponse)
def train(
    session_id: str,
    payload: Optional[TrainRequest] = None,
    user: User = Depends(get_current_user),
    db: DBSession = Depends(get_db),
) -> TrainResponse:
    """Fit a per-session gaze model from that session's calibration data.

    A plain `def`: cross-validated model selection is CPU work, and as
    `async def` it held up every other request (live gaze frames included).

    Per session, per sitting: the pupil-to-screen mapping depends on head
    position, seating distance, lighting and camera angle, none of which
    survive a change of participant or setup.

    The body is optional -- training with no arguments is the common case.
    Defaulted here rather than in the signature: a `TrainRequest()` default
    would build one instance at import time and share it across every request,
    which is a mutable process-wide object masquerading as a per-call default.
    """
    try:
        owned_calibration(session_id, user, db)
    except HTTPException as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"no calibration session {session_id!r} -- calibrate first",
        ) from exc
    payload = payload or TrainRequest()
    try:
        result = train_session(
            session_id,
            min_confidence=payload.min_confidence,
            viewing_distance_cm=payload.viewing_distance_cm,
            screen_diagonal_in=payload.screen_diagonal_in,
            feature_set=payload.feature_set,
            degree=payload.degree,
        )
    except SessionNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"no calibration session {session_id!r} -- calibrate first",
        ) from exc
    except InsufficientCalibrationData as exc:
        # 422 rather than 500: the request was well-formed, the stored
        # calibration just isn't good enough to fit anything on.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    # A retrained session must not keep serving the old model from cache.
    clear_estimator(session_id)

    model = result.model
    diagonal = (model.screen_width ** 2 + model.screen_height ** 2) ** 0.5
    usable = result.median_error_px <= POOR_FIT_PX_FRACTION * diagonal

    return TrainResponse(
        session_id=model.session_id,
        participant_id=model.participant_id,
        n_points=model.n_points,
        n_samples=model.n_samples,
        selection=result.selection,
        metrics=result.metrics,
        training_metrics=result.training_metrics,
        model_path=str(result.model_path) if result.model_path else None,
        trained_in_ms=result.trained_in_ms,
        usable_for_attribution=usable,
        warnings=result.warnings,
    )


@router.get("/models", response_model=List[ModelSummary])
async def list_trained_models(
    user: User = Depends(get_current_user),
    db: DBSession = Depends(get_db),
) -> List[ModelSummary]:
    """The caller's own models only."""
    mine = owned_calibration_ids(user, db)
    return [ModelSummary(**m) for m in list_models() if m["session_id"] in mine]


@router.get("/models/{session_id}", response_model=TrainResponse)
async def get_model(
    session_id: str,
    user: User = Depends(get_current_user),
    db: DBSession = Depends(get_db),
) -> TrainResponse:
    """A trained model's stored accuracy, without retraining it."""
    _owned(session_id, user, db)
    if not has_model(session_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"no trained gaze model for session {session_id!r}",
        )
    model = load_model(session_id)
    diagonal = (model.screen_width ** 2 + model.screen_height ** 2) ** 0.5
    median = model.metrics.get("median_error_px", 0.0)

    return TrainResponse(
        session_id=model.session_id,
        participant_id=model.participant_id,
        n_points=model.n_points,
        n_samples=model.n_samples,
        selection=model.selection,
        metrics=model.metrics,
        # Null, not a copy of `metrics`. A stored model no longer has the
        # calibration data it was fitted to, so its training error cannot be
        # recomputed -- and echoing the held-out numbers here would hand a
        # caller a different measurement under this field's name, making the
        # overfitting gap it exists to expose look like exactly zero.
        training_metrics=None,
        model_path=None,
        trained_in_ms=0.0,
        usable_for_attribution=median <= POOR_FIT_PX_FRACTION * diagonal,
        warnings=[],
        validation_pass=model.metrics.get(VALIDATION_KEY),
    )


@router.delete("/models/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_trained_model(
    session_id: str,
    user: User = Depends(get_current_user),
    db: DBSession = Depends(get_db),
) -> None:
    _owned(session_id, user, db)
    clear_estimator(session_id)
    if not delete_model(session_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"no trained gaze model for session {session_id!r}",
        )


@router.post("/models/{session_id}/estimate", response_model=EstimateResponse)
async def estimate(
    session_id: str,
    payload: EstimateRequest,
    user: User = Depends(get_current_user),
    db: DBSession = Depends(get_db),
) -> EstimateResponse:
    """One frame's pupil positions -> one screen coordinate."""
    _owned(session_id, user, db)
    est = _estimator(session_id, payload.smoothing)
    point = est.estimate(
        left=_to_pupil(payload.left),
        right=_to_pupil(payload.right),
        timestamp=payload.timestamp,
        confidence=payload.confidence,
    )
    return EstimateResponse(
        session_id=session_id,
        gaze=GazePointModel(**point.to_dict()),
        model_median_error_px=est.median_error_px,
    )


@router.post("/models/{session_id}/estimate/batch", response_model=EstimateBatchResponse)
async def estimate_batch(
    session_id: str,
    payload: EstimateBatchRequest,
    user: User = Depends(get_current_user),
    db: DBSession = Depends(get_db),
) -> EstimateBatchResponse:
    """A burst of frames -> a slice of the gaze stream.

    Invalid frames are returned in place rather than dropped, so the caller
    can see where the gaps are -- a missing frame silently removed would read
    downstream as continuous attention.
    """
    _owned(session_id, user, db)
    est = _estimator(session_id, payload.smoothing)
    points = est.estimate_batch([
        {
            "left": _to_pupil(f.left),
            "right": _to_pupil(f.right),
            "timestamp": f.timestamp,
            "confidence": f.confidence,
        }
        for f in payload.frames
    ])
    valid = sum(1 for p in points if p.valid)
    return EstimateBatchResponse(
        session_id=session_id,
        gaze=[GazePointModel(**p.to_dict()) for p in points],
        valid_count=valid,
        invalid_count=len(points) - valid,
        model_median_error_px=est.median_error_px,
    )


__all__ = ["router"]


@router.post("/models/{session_id}/validate", response_model=ValidateResponse)
def validate(
    session_id: str,
    payload: ValidateRequest,
    user: User = Depends(get_current_user),
    db: DBSession = Depends(get_db),
) -> ValidateResponse:
    """Score the model on one fresh dot shown AFTER calibration.

    The one endpoint here that takes webcam frames rather than pupil
    coordinates: validation has to run the same frame -> cv -> model path
    the live session runs, or it measures something else. Trains the model
    first if the calibration hasn't been trained yet.

    A plain `def`, not `async def`: decoding and landmarking are blocking
    CPU work, and FastAPI runs sync handlers in its threadpool instead of
    on the event loop.
    """
    import cv

    try:
        owned_calibration(session_id, user, db)
    except HTTPException as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"no calibration session {session_id!r} -- calibrate first",
        ) from exc

    if not has_model(session_id):
        try:
            train_session(session_id)
        except SessionNotFound as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"no calibration session {session_id!r} -- calibrate first",
            ) from exc
        except InsufficientCalibrationData as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        clear_estimator(session_id)

    estimator = _estimator(session_id)
    estimator.reset()
    pipeline = cv.get_pipeline()
    frames = [pipeline.process_encoded(frame) for frame in payload.frames]
    points = [estimator.estimate_frame_result(fr) for fr in frames]

    result = score_point(points, payload.target_x, payload.target_y, estimator.model)
    summary = record_point(estimator.model, payload.point_index, result)
    save_model(estimator.model)
    _append_validation_frames(session_id, payload, frames, points)

    return ValidateResponse(
        session_id=session_id, point_index=payload.point_index,
        point=result, summary=summary,
    )


@router.post("/models/{session_id}/position-check", response_model=PositionCheckResponse)
def check_position(
    session_id: str,
    payload: PositionCheckRequest,
    user: User = Depends(get_current_user),
    db: DBSession = Depends(get_db),
) -> PositionCheckResponse:
    """Before a new test: is the participant still sitting where they calibrated?

    The gaze model maps eye position to the screen for the head pose it was
    calibrated in. Someone who has moved their chair, turned, or sat closer
    since then would get confidently wrong gaze for the whole test, so the
    frontend runs this first and asks for a recalibration on "moved".

    Frames go through the same cv pipeline as the live session and are not
    stored. Sync for the same reason as validate().
    """
    import cv

    _owned(session_id, user, db)
    estimator = _estimator(session_id)
    pipeline = cv.get_pipeline()
    proxies = [pipeline.process_encoded(frame).head_proxy for frame in payload.frames]
    return PositionCheckResponse(session_id=session_id,
                                 **position_check(proxies, estimator.model.pose_ref))
