"""
cleanup.py

Removing a user's data from disk, not just from the database.

A session's rows are only part of it. On disk it also owns:
    <DATA_DIR>/<id>_gaze.jsonl          the raw gaze stream
    <DATA_DIR>/<id>/                    heatmap, eye path, dwell chart, HTML, PDF
    <DATA_DIR>/captures/<file>.png      the page screenshot (URL capture or upload)

Deleting a session used to remove only the gaze file, so the report files and
the screenshot of the page outlived the "delete". Everything here is limited
to paths inside DATA_DIR: a path stored in the database is never trusted to
point somewhere safe to delete.
"""

import shutil
from pathlib import Path
from typing import Iterable, Optional

from . import db as _db


def _inside_data_dir(path: Path) -> bool:
    try:
        path.resolve().relative_to(Path(_db.DATA_DIR).resolve())
        return True
    except (ValueError, OSError):
        return False


def _unlink(path: Optional[str]) -> None:
    if not path:
        return
    p = Path(path)
    if _inside_data_dir(p):
        p.unlink(missing_ok=True)


def session_files(session) -> Iterable[str]:
    """Every file path the session's rows point at (may not all exist)."""
    yield session.gaze_path
    yield (session.capture_meta or {}).get("screenshot_path")
    report = session.report
    if report is not None:
        for attr in ("html_path", "pdf_path", "heatmap_path", "scanpath_path"):
            yield getattr(report, attr, None)


def remove_session_files(session) -> None:
    """Delete everything on disk that belongs to one session.

    Call before deleting the row (the paths live on it). Missing files are
    fine: a failed or half-finished session may never have written them.
    """
    for path in session_files(session):
        _unlink(path)
    out_dir = Path(_db.DATA_DIR) / session.id
    if session.id and out_dir.is_dir() and _inside_data_dir(out_dir):
        shutil.rmtree(out_dir, ignore_errors=True)


def remove_calibration(calibration_session_id: str) -> None:
    """Delete a calibration recording and the gaze model trained from it."""
    from calibration.storage import get_store
    from gaze_estimation import clear_estimator, delete_model

    get_store().delete(calibration_session_id)
    clear_estimator(calibration_session_id)
    delete_model(calibration_session_id)


__all__ = ["remove_session_files", "remove_calibration", "session_files"]
