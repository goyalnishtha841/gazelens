"""
captures.py

Website previews kept so the test runs against exactly what was previewed.

The "My own website" flow captures the page twice if nothing joins the two
steps: once for the preview (POST /api/render/capture) and again when the
session is created. The participant then looks at the first screenshot while
their gaze is scored against element boxes detected on the second -- and on
any page with a carousel, an advert or a cookie banner the two differ. If the
second capture failed, the session fell back to placeholder boxes even though
the preview had worked.

So the preview is stored under an id, owned by the user who asked for it, and
POST /api/sessions accepts that id. The session gets its own copy of the
screenshot (deleting the session must not break a retry from the same
preview, and vice versa). Previews nobody used expire after PREVIEW_TTL.

    <DATA_DIR>/previews/<capture_id>.json   owner, url, capture result
    <DATA_DIR>/previews/<capture_id>.png    the screenshot
"""

import json
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Optional

from . import db as _db

# Long enough to look over a preview, adjust the camera and start; short
# enough that abandoned screenshots of other people's pages don't pile up.
PREVIEW_TTL_SECONDS = 2 * 60 * 60

_ID = re.compile(r"^cap_[0-9a-f]{32}$")


class PreviewNotFound(LookupError):
    """No usable preview with that id for this user (missing, expired, or not theirs)."""


def _dir() -> Path:
    return Path(_db.DATA_DIR) / "previews"


def sweep_expired(now: Optional[float] = None) -> int:
    """Delete previews older than the TTL. Cheap; called on every new capture."""
    now = time.time() if now is None else now
    removed = 0
    folder = _dir()
    if not folder.is_dir():
        return 0
    for meta in folder.glob("cap_*.json"):
        try:
            age = now - meta.stat().st_mtime
        except OSError:
            continue
        if age > PREVIEW_TTL_SECONDS:
            meta.unlink(missing_ok=True)
            meta.with_suffix(".png").unlink(missing_ok=True)
            removed += 1
    return removed


def store_preview(user_id: str, url: str, result: dict, screenshot: Optional[Path]) -> str:
    """Keep a capture result (CaptureResult.to_dict()) for later use; returns its id."""
    sweep_expired()
    folder = _dir()
    folder.mkdir(parents=True, exist_ok=True)
    capture_id = f"cap_{uuid.uuid4().hex}"
    has_png = bool(screenshot and Path(screenshot).exists())
    if has_png:
        shutil.copyfile(screenshot, folder / f"{capture_id}.png")
    data = {k: v for k, v in result.items() if k != "screenshot_path"}
    (folder / f"{capture_id}.json").write_text(
        json.dumps({"owner_id": user_id, "url": url, "has_screenshot": has_png,
                    "created_at": time.time(), "result": data}),
        encoding="utf-8",
    )
    return capture_id


def load_preview(capture_id: str, user_id: str, session_png: Path) -> dict:
    """The stored capture as a CaptureResult.to_dict() dict, screenshot copied
    to `session_png` (the session's own file). Raises PreviewNotFound."""
    if not _ID.match(capture_id or ""):
        raise PreviewNotFound(capture_id)
    meta_path = _dir() / f"{capture_id}.json"
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise PreviewNotFound(capture_id) from None
    if meta.get("owner_id") != user_id:
        raise PreviewNotFound(capture_id)
    if time.time() - float(meta.get("created_at") or 0) > PREVIEW_TTL_SECONDS:
        raise PreviewNotFound(capture_id)

    result = dict(meta["result"])
    result["url"] = result.get("url") or meta.get("url")
    result["screenshot_path"] = None
    png = meta_path.with_suffix(".png")
    if meta.get("has_screenshot") and png.exists():
        session_png.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(png, session_png)
        result["screenshot_path"] = str(session_png)
    return result


def delete_user_previews(user_id: str) -> int:
    """Remove every preview a user made (account deletion)."""
    removed = 0
    folder = _dir()
    if not folder.is_dir():
        return 0
    for meta in folder.glob("cap_*.json"):
        try:
            owner = json.loads(meta.read_text(encoding="utf-8")).get("owner_id")
        except (OSError, json.JSONDecodeError):
            continue
        if owner == user_id:
            meta.unlink(missing_ok=True)
            meta.with_suffix(".png").unlink(missing_ok=True)
            removed += 1
    return removed


__all__ = [
    "PREVIEW_TTL_SECONDS",
    "PreviewNotFound",
    "store_preview",
    "load_preview",
    "sweep_expired",
    "delete_user_previews",
]
