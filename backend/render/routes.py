"""
routes.py

    POST /api/render/capture        screenshot + detect elements for a URL
    POST /api/render/detect-image   detect elements on an uploaded screenshot

Thin, same as the other routers. The session API calls `capture_page()`
in-process rather than over HTTP; this endpoint exists so a URL's detected
layout can be previewed before a participant is sat in front of it -- which
matters, because auto-detection is heuristic and worth eyeballing first.

SSRF NOTE: this endpoint fetches a URL the caller supplies, from the server.
Loopback and private ranges are refused -- for the URL as typed (see
_reject_private) and, inside Chromium, for every redirect hop and subresource
(capture_page(block_private=True)) -- so it can't be used to reach services on
the study machine's network. That check is a guardrail, not a security
boundary -- DNS can still resolve a public name to a private address -- so
the router requires a logged-in user, and it belongs off the public internet.
"""

import base64
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from api.captures import store_preview
from api.deps import get_current_user
from api.models import User

from .capture import (
    DEFAULT_VIEWPORT,
    PrivateAddressBlocked,
    RenderUnavailable,
    capture_page,
    private_address_reason,
)

router = APIRouter(
    prefix="/api/render",
    tags=["render"],
    dependencies=[Depends(get_current_user)],
)


class CaptureRequest(BaseModel):
    url: str = Field(..., max_length=2048)
    viewport_width: int = Field(DEFAULT_VIEWPORT[0], ge=320, le=3840)
    viewport_height: int = Field(DEFAULT_VIEWPORT[1], ge=240, le=2160)
    timeout_ms: int = Field(30_000, ge=1_000, le=120_000)


class CaptureResponse(BaseModel):
    url: str
    final_url: str
    title: str
    viewport: List[int]
    layout: Dict[str, dict]
    detected: int
    kept: int
    below_fold_dropped: int
    too_small_dropped: int
    too_large_dropped: int
    low_confidence_fraction: float
    classification: Dict[str, dict]
    warnings: List[str]
    # base64 PNG, so a preview (e.g. the live-session "any URL" flow) can show
    # the participant what was actually rendered without a second endpoint
    # for static file access. None only if the screenshot itself failed to
    # write -- capture succeeding but the image failing is a real, rare case
    # worth distinguishing from "no screenshot was ever requested".
    screenshot_base64: Optional[str] = None
    # Pass to POST /api/sessions (capture_id) so the test is scored against
    # this exact capture rather than a second, possibly different, one.
    capture_id: Optional[str] = None


def _reject_private(url: str) -> None:
    """Refuse loopback/private/link-local targets before launching Chromium."""
    reason = private_address_reason(url)
    if reason:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"{reason}. Point this at a public URL.",
        )


@router.post("/capture", response_model=CaptureResponse)
def capture(payload: CaptureRequest, user: User = Depends(get_current_user)) -> CaptureResponse:
    """Screenshot a URL and detect its elements.

    A plain `def`: Chromium takes seconds, and as `async def` the wait sat on
    the event loop and stalled every other request (live gaze frames
    included) until the capture finished. FastAPI runs this in its
    threadpool instead.
    """
    if not payload.url.startswith(("http://", "https://")):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="url must start with http:// or https://",
        )
    _reject_private(payload.url)

    with tempfile.TemporaryDirectory(prefix="fixation_render_") as tmp_dir:
        screenshot_path = Path(tmp_dir) / "capture.png"
        try:
            result = capture_page(
                payload.url,
                viewport=(payload.viewport_width, payload.viewport_height),
                screenshot_path=screenshot_path,
                timeout_ms=payload.timeout_ms,
                block_private=True,
            )
        except PrivateAddressBlocked as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"{exc}. Point this at a public URL.",
            ) from exc
        except RenderUnavailable as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
            ) from exc
        except Exception as exc:            # noqa: BLE001
            # A page that won't load is the caller's problem, not a server fault.
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"could not capture {payload.url}: {type(exc).__name__}: {exc}",
            ) from exc

        # Encoded and returned inline rather than left on disk behind a
        # second "fetch this screenshot" endpoint -- that would mean serving
        # arbitrary paths off this machine, which is exactly the kind of
        # surface CONTRACT.md's SSRF note says to keep this API away from.
        # The temp dir (and the file in it) is removed as soon as this block
        # exits either way.
        screenshot_b64 = None
        if screenshot_path.exists():
            screenshot_b64 = base64.b64encode(screenshot_path.read_bytes()).decode("ascii")

        data = result.to_dict()
        # Kept (owned by this user, expiring) so the session can reuse it.
        # Only a capture with elements can be tested, so only that is kept.
        capture_id = (store_preview(user.id, payload.url, data, screenshot_path)
                      if data.get("layout") else None)

    data.pop("screenshot_path", None)
    return CaptureResponse(**data, screenshot_base64=screenshot_b64, capture_id=capture_id)



class DetectImageRequest(BaseModel):
    image_base64: str = Field(..., max_length=15_000_000,
                              description="PNG/JPEG/WebP, raw base64 or a data: URL")


class DetectImageResponse(BaseModel):
    width: int
    height: int
    elements: List[dict]       # label, type, importance, bbox [x,y,w,h] 0-1, confidence, why
    seconds: float


@router.post("/detect-image", response_model=DetectImageResponse)
def detect_image(payload: DetectImageRequest) -> DetectImageResponse:
    """Suggest element boxes for an uploaded screenshot (see image_detect.py).

    Nothing is stored: the image is checked and decoded exactly as a real
    upload would be (api/uploads.decode_image), searched, and dropped. The
    web app shows the result as editable boxes. Plain `def`: OCR and OpenCV
    are CPU work and run in the threadpool, off the event loop.
    """
    import time

    from api.uploads import UploadError, decode_image

    from .image_detect import detect_from_png

    try:
        png, (width, height) = decode_image(payload.image_base64)
    except UploadError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    t0 = time.perf_counter()
    try:
        elements = detect_from_png(png)
    except ImportError as exc:     # pragma: no cover - OCR model not installed
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail=f"automatic detection is unavailable: {exc}") from exc
    return DetectImageResponse(width=width, height=height, elements=elements,
                               seconds=round(time.perf_counter() - t0, 2))


__all__ = ["router"]
