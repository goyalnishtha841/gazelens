"""
test_workflows.py

Run with: python test_workflows.py   (from inside backend/api)

The joins between features, over real HTTP (fastapi.testclient) against the
assembled app -- the places where each piece worked on its own but the flow
through them didn't:

    1. A website test is scored against the preview the tester saw
       (capture_id), not a second capture; a page that can't be captured is
       refused instead of being run on placeholder boxes.
    2. Notes typed during a recording are saved, reach the report and the
       PDF's HTML (escaped), and are refused once the report is building.
    3. Deleting a test removes its files from disk, not just its rows.
    4. A long page with no recorded scrolling says so on the report.
    5. Account settings: change name, change password (signs out every other
       token), and delete the account with all its data.
    6. Slow handlers are plain `def`, so they run in the threadpool instead of
       stalling every other request on the event loop.

Same shape as the other suites: flat script, check() counter, non-zero exit
on failure. No network, no Chromium, no webcam: the page capture is faked and
the calibration is synthetic.
"""

import inspect
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

# Must be set before api.db is imported -- it reads these at module scope.
_TMP = Path(tempfile.mkdtemp(prefix="gazelens_workflow_test_"))
os.environ["FIXATION_DATABASE_URL"] = f"sqlite:///{(_TMP / 'test.db').as_posix()}"
os.environ["FIXATION_DATA_DIR"] = str(_TMP / "data")
os.environ["GAZELENS_LLM"] = "off"
os.environ.setdefault(
    "FIXATION_SECRET_KEY",
    "test-only-key-not-for-deployment-0123456789abcdef",
)

from fastapi.testclient import TestClient                          # noqa: E402

import gaze_estimation.training as ge_training                     # noqa: E402
import render.routes as render_routes                              # noqa: E402
from api import auth_routes, captures, pipeline, session_routes    # noqa: E402
from api.db import DATA_DIR, SessionLocal                          # noqa: E402
from api.main import app                                           # noqa: E402
from api.models import STATUS_PROCESSING, Session as SessionModel, User  # noqa: E402
from calibration import routes as calibration_routes               # noqa: E402
from calibration.storage import CalibrationStore, set_store        # noqa: E402
from gaze_estimation import routes as gaze_routes, set_model_dir   # noqa: E402
from gaze_estimation.synthetic import generate_calibration_session  # noqa: E402
from render.capture import CaptureResult                           # noqa: E402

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


# A real page-sized PNG, so the heatmap and eye path can be drawn over it.
def _png() -> bytes:
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (1280, 720), (245, 245, 242)).save(buf, format="PNG")
    return buf.getvalue()


PNG = _png()

LAYOUT = {
    "hero": {"bbox": [0.05, 0.10, 0.50, 0.30], "importance": "medium", "type": "image"},
    "headline": {"bbox": [0.60, 0.10, 0.35, 0.10], "importance": "medium", "type": "text"},
    "signup_button": {"bbox": [0.60, 0.25, 0.25, 0.08], "importance": "high", "type": "CTA"},
}

capture_calls = []


def fake_capture(url, viewport=(1280, 720), screenshot_path=None, timeout_ms=30_000,
                 block_private=True, layout=None, scope="viewport", document_size=(1280, 720)):
    """Stands in for Chromium in /api/render/capture."""
    capture_calls.append(url)
    if screenshot_path:
        Path(screenshot_path).write_bytes(PNG)
    return CaptureResult(
        url=url, final_url=url, title="Example", viewport=tuple(viewport),
        layout=dict(LAYOUT if layout is None else layout),
        screenshot_path=str(screenshot_path) if screenshot_path else None,
        scope=scope, document_size=tuple(document_size), detected=5, kept=3,
    )


def must_not_capture(*_a, **_kw):
    raise AssertionError("the session captured the page again instead of using the preview")


def gaze_points(n=300, seconds=30.0):
    """Gaze resting on each element in turn, 10 Hz -- enough for fixations."""
    centres = [(0.30, 0.25), (0.77, 0.15), (0.72, 0.29)]
    pts = []
    for i in range(n):
        cx, cy = centres[(i * len(centres)) // n]
        pts.append({"timestamp": i * seconds / n, "x": cx, "y": cy,
                    "valid": True, "confidence": 1.0})
    return pts


cal_dir = _TMP / "calibration"
model_dir = _TMP / "models"
store = CalibrationStore(data_dir=cal_dir)
set_store(store)
set_model_dir(model_dir)
_saved_model_dir = ge_training.MODEL_DIR
ge_training.MODEL_DIR = model_dir
_real_render_capture = render_routes.capture_page
_real_pipeline_capture = pipeline.capture_page

try:
    with TestClient(app) as client:

        def signup(email, password="Correct-Horse-1"):
            r = client.post("/api/auth/signup",
                            json={"email": email, "full_name": "Test User", "password": password})
            assert r.status_code == 201, r.text
            body = r.json()
            return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]

        def calibrate(user_id, seed):
            cal = generate_calibration_session(pattern=16, samples_per_point=12,
                                               participant_id=f"p_{seed}", seed=seed)
            cal.owner_id = user_id
            store.save(cal)
            store.complete(cal)
            return cal

        def record_and_finish(headers, session_id, cal, gaze=None):
            """Link the calibration, record gaze, finalise, wait for the report."""
            r = client.post(f"/api/sessions/{session_id}/calibration", headers=headers, json={
                "calibration_session_id": cal.session_id,
                "screen_width": cal.screen_width, "screen_height": cal.screen_height})
            assert r.status_code == 200 and r.json()["gaze_model_trained"], r.text
            r = client.post(f"/api/sessions/{session_id}/gaze", headers=headers,
                            json={"gaze": gaze or gaze_points()})
            assert r.status_code == 200, r.text
            r = client.post(f"/api/sessions/{session_id}/finalize", headers=headers)
            assert r.status_code == 200, r.text
            deadline = time.time() + 60
            while time.time() < deadline:
                r = client.get(f"/api/sessions/{session_id}/report", headers=headers)
                if r.status_code == 200:
                    return r.json()
                if r.json().get("status") == "failed":
                    raise AssertionError(r.json())
                time.sleep(0.2)
            raise AssertionError("report never finished")

        alice, alice_id = signup("alice@example.com")
        bob, bob_id = signup("bob@example.com")
        alice_cal = calibrate(alice_id, seed=11)

        # ==============================================================
        print("1. website tests use the previewed capture")
        render_routes.capture_page = fake_capture
        r = client.post("/api/render/capture", headers=alice, json={"url": "https://example.com"})
        check("preview capture -> 200", r.status_code == 200)
        preview = r.json()
        capture_id = preview.get("capture_id")
        check("the preview has a capture_id", bool(capture_id) and capture_id.startswith("cap_"))
        check("the preview still returns its screenshot", bool(preview.get("screenshot_base64")))
        preview_png = Path(DATA_DIR) / "previews" / f"{capture_id}.png"
        check("the preview's screenshot is kept", preview_png.exists())

        pipeline.capture_page = must_not_capture
        r = client.post("/api/sessions", headers=alice, json={
            "mode": "url", "target_url": "https://example.com", "capture_id": capture_id})
        check("starting with the capture_id -> 201 (no second capture)", r.status_code == 201)
        url_session = r.json()
        detail = client.get(f"/api/sessions/{url_session['id']}", headers=alice).json()
        check("the session is scored against the previewed boxes",
              set(detail["element_layout"]) == set(LAYOUT))
        shot = (detail.get("capture_meta") or {}).get("screenshot_path")
        check("the session has its own copy of the screenshot",
              bool(shot) and Path(shot).exists() and Path(shot) != preview_png)

        r = client.post("/api/sessions", headers=bob, json={
            "mode": "url", "target_url": "https://example.com", "capture_id": capture_id})
        check("someone else's preview can't be used -> 422", r.status_code == 422)
        r = client.post("/api/sessions", headers=alice, json={
            "mode": "url", "target_url": "https://example.com", "capture_id": "cap_../../etc"})
        check("a malformed capture_id -> 422", r.status_code == 422)

        meta_path = preview_png.with_suffix(".json")
        meta = json.loads(meta_path.read_text())
        meta["created_at"] -= captures.PREVIEW_TTL_SECONDS + 60
        meta_path.write_text(json.dumps(meta))
        r = client.post("/api/sessions", headers=alice, json={
            "mode": "url", "target_url": "https://example.com", "capture_id": capture_id})
        check("an expired preview -> 422 asking to load the page again",
              r.status_code == 422 and "load the page again" in r.json()["detail"])
        old = time.time() - captures.PREVIEW_TTL_SECONDS - 60
        os.utime(meta_path, (old, old))
        captures.sweep_expired()
        check("expired previews are swept from disk",
              not meta_path.exists() and not preview_png.exists())

        render_routes.capture_page = lambda url, **kw: fake_capture(url, layout={}, **kw)
        r = client.post("/api/render/capture", headers=alice, json={"url": "https://example.org"})
        check("a capture with nothing to track gets no capture_id",
              r.status_code == 200 and r.json().get("capture_id") is None)
        render_routes.capture_page = fake_capture

        before = client.get("/api/sessions", headers=alice).json()["total"]
        pipeline.capture_page = lambda url, **kw: {
            "ok": False, "layout": {}, "target_url": url, "reason": "TimeoutError: never loaded"}
        r = client.post("/api/sessions", headers=alice, json={
            "mode": "url", "target_url": "https://down.example"})
        check("a page that can't be captured is refused -> 422", r.status_code == 422)
        check("...with the reason", "TimeoutError" in r.json().get("detail", ""))
        check("...and no half-made test is left in the list",
              client.get("/api/sessions", headers=alice).json()["total"] == before)
        pipeline.capture_page = must_not_capture

        # ==============================================================
        print("\n2. notes typed during a recording")
        sid = client.post("/api/sessions", headers=alice, json={
            "mode": "test_ui", "ui_page": "form_page"}).json()["id"]
        r = client.post(f"/api/sessions/{sid}/notes", headers=alice,
                        json={"text": "  Hesitated at the submit button  ", "at_ms": 12_500})
        check("saving a note -> 201", r.status_code == 201)
        check("the note is trimmed and timed",
              r.json()["notes"] == [{"text": "Hesitated at the submit button", "at_ms": 12_500}])
        client.post(f"/api/sessions/{sid}/notes", headers=alice,
                    json={"text": "<script>alert(1)</script> looked lost", "at_ms": 31_000})
        check("a blank note -> 422",
              client.post(f"/api/sessions/{sid}/notes", headers=alice,
                          json={"text": "   "}).status_code == 422)
        check("someone else can't add notes -> 404",
              client.post(f"/api/sessions/{sid}/notes", headers=bob,
                          json={"text": "x"}).status_code == 404)
        check("notes are on the session",
              len(client.get(f"/api/sessions/{sid}", headers=alice).json()["notes"]) == 2)

        report = record_and_finish(alice, sid, alice_cal)
        check("the report carries the notes",
              [n["text"] for n in report["notes"]]
              == ["Hesitated at the submit button", "<script>alert(1)</script> looked lost"])
        check("the stored analysis carries them too",
              len(report["pipeline_result"].get("session_notes", [])) == 2)
        html = Path(report["html_path"]).read_text(encoding="utf-8")
        check("the PDF's HTML shows the notes with their times",
              "Hesitated at the submit button" in html and "00:12" in html)
        check("note text is escaped in the PDF's HTML",
              "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html)
        check("a note after the report was built -> 409",
              client.post(f"/api/sessions/{sid}/notes", headers=alice,
                          json={"text": "late"}).status_code == 409)

        # ==============================================================
        print("\n3. deleting a test removes its files")
        url_report = record_and_finish(alice, url_session["id"], alice_cal)
        files = [url_report[k] for k in ("html_path", "heatmap_path", "scanpath_path")
                 if url_report.get(k)]
        if url_report.get("pdf_path"):
            files.append(url_report["pdf_path"])
        gaze_file = pipeline.gaze_path_for(DATA_DIR, url_session["id"])
        check("the report's files exist before deleting",
              len(files) >= 3 and all(Path(f).exists() for f in files))
        r = client.delete(f"/api/sessions/{url_session['id']}", headers=alice)
        check("delete -> 204", r.status_code == 204)
        check("report files are gone", not any(Path(f).exists() for f in files))
        check("the report folder is gone", not (Path(DATA_DIR) / url_session["id"]).exists())
        check("the gaze stream is gone", not Path(gaze_file).exists())
        check("the page screenshot is gone", not Path(shot).exists())

        busy = client.post("/api/sessions", headers=alice, json={
            "mode": "test_ui", "ui_page": "login_page"}).json()["id"]
        with SessionLocal() as db:
            row = db.get(SessionModel, busy)
            row.status = STATUS_PROCESSING
            from datetime import datetime, timezone
            row.processing_started_at = datetime.now(timezone.utc)
            db.commit()
        check("a test whose report is being built can't be deleted -> 409",
              client.delete(f"/api/sessions/{busy}", headers=alice).status_code == 409)
        with SessionLocal() as db:
            db.get(SessionModel, busy).status = "created"
            db.commit()

        # ==============================================================
        print("\n4. a long page with no recorded scrolling says so")
        render_routes.capture_page = lambda url, **kw: fake_capture(
            url, scope="document", document_size=(1280, 2880), **kw)
        long_id = client.post("/api/render/capture", headers=alice,
                              json={"url": "https://example.net"}).json()["capture_id"]
        long_sid = client.post("/api/sessions", headers=alice, json={
            "mode": "url", "target_url": "https://example.net", "capture_id": long_id}).json()["id"]
        long_report = record_and_finish(alice, long_sid, alice_cal)
        check("the report warns that no scrolling was recorded",
              any("No scrolling was recorded" in w for w in long_report["warnings"]))
        check("...and the PDF's HTML says so too",
              "No scrolling was recorded" in Path(long_report["html_path"]).read_text(encoding="utf-8"))
        render_routes.capture_page = fake_capture

        # ==============================================================
        print("\n5. account settings")
        r = client.patch("/api/auth/me", headers=alice, json={"full_name": "  Alice   Smith "})
        check("changing the name -> 200, tidied", r.status_code == 200
              and r.json()["full_name"] == "Alice Smith")
        check("a name with no letters -> 422",
              client.patch("/api/auth/me", headers=alice, json={"full_name": "123"}).status_code == 422)
        check("/me says the account has a password",
              client.get("/api/auth/me", headers=alice).json()["has_password"] is True)

        r = client.post("/api/auth/me/password", headers=alice,
                        json={"current_password": "Wrong-Horse-9", "new_password": "Brand-New-Pass-7"})
        check("wrong current password -> 403 (not 401, which would sign the app out)",
              r.status_code == 403)
        r = client.post("/api/auth/me/password", headers=alice,
                        json={"current_password": "Correct-Horse-1", "new_password": "weakpass"})
        check("a weak new password -> 422", r.status_code == 422)
        r = client.post("/api/auth/me/password", headers=alice,
                        json={"current_password": "Correct-Horse-1", "new_password": "Correct-Horse-1"})
        check("the same password again -> 422", r.status_code == 422)

        time.sleep(1.1)     # tokens are second-granular: make "before" unambiguous
        old_alice = alice
        r = client.post("/api/auth/me/password", headers=alice,
                        json={"current_password": "Correct-Horse-1", "new_password": "Brand-New-Pass-7"})
        check("changing the password -> 200 with a new token",
              r.status_code == 200 and r.json().get("access_token"))
        alice = {"Authorization": f"Bearer {r.json()['access_token']}"}
        check("the old token (every other device) is signed out",
              client.get("/api/auth/me", headers=old_alice).status_code == 401)
        check("the new token works", client.get("/api/auth/me", headers=alice).status_code == 200)
        check("the old password no longer logs in",
              client.post("/api/auth/login", json={"email": "alice@example.com",
                                                   "password": "Correct-Horse-1"}).status_code == 401)
        check("the new password does",
              client.post("/api/auth/login", json={"email": "alice@example.com",
                                                   "password": "Brand-New-Pass-7"}).status_code == 200)

        for _ in range(auth_routes.account_limiter.max_failures):
            client.post("/api/auth/me/password", headers=bob,
                        json={"current_password": "nope", "new_password": "Another-Pass-8"})
        r = client.post("/api/auth/me/password", headers=bob,
                        json={"current_password": "Correct-Horse-1", "new_password": "Another-Pass-8"})
        check("too many wrong passwords -> 429, even with the right one", r.status_code == 429)
        auth_routes.account_limiter.reset(bob_id)

        # A Google-made account has no password: it can set one without a
        # current password, and deletes by typing its email.
        with SessionLocal() as db:
            g = User(email="gina@example.com", full_name="Gina", password_hash="", google_sub="g-123")
            db.add(g)
            db.commit()
            gina_id = g.id
        from api.security import create_access_token
        gina = {"Authorization": f"Bearer {create_access_token(gina_id)}"}
        check("/me says a Google account has no password",
              client.get("/api/auth/me", headers=gina).json()["has_password"] is False)
        check("deleting a Google account with the wrong email -> 403",
              client.request("DELETE", "/api/auth/me", headers=gina,
                             json={"confirm_email": "someone@else.com"}).status_code == 403)
        check("deleting it by typing its email -> 204",
              client.request("DELETE", "/api/auth/me", headers=gina,
                             json={"confirm_email": " GINA@example.com "}).status_code == 204)

        # Delete alice: everything she owns goes, on disk too.
        alice_sessions = [s["id"] for s in
                          client.get("/api/sessions?limit=100", headers=alice).json()["sessions"]]
        client.post("/api/render/capture", headers=alice, json={"url": "https://example.com"})
        cal_json = cal_dir / f"{alice_cal.session_id}.json"
        model_file = ge_training.model_path_for(alice_cal.session_id, model_dir)
        check("alice has tests, a calibration, a gaze model and a preview on disk",
              alice_sessions and cal_json.exists() and model_file.exists()
              and any((Path(DATA_DIR) / "previews").glob("cap_*.json")))
        check("deleting with the wrong password -> 403",
              client.request("DELETE", "/api/auth/me", headers=alice,
                             json={"password": "Correct-Horse-1"}).status_code == 403)
        r = client.request("DELETE", "/api/auth/me", headers=alice,
                           json={"password": "Brand-New-Pass-7"})
        check("deleting the account -> 204", r.status_code == 204)
        check("her token no longer works", client.get("/api/auth/me", headers=alice).status_code == 401)
        check("she can't log in",
              client.post("/api/auth/login", json={"email": "alice@example.com",
                                                   "password": "Brand-New-Pass-7"}).status_code == 401)
        with SessionLocal() as db:
            check("her tests are gone from the database",
                  db.query(SessionModel).filter(SessionModel.user_id == alice_id).count() == 0)
        check("her report folders are gone",
              not any((Path(DATA_DIR) / s).exists() for s in alice_sessions))
        check("her calibration recording is gone",
              not cal_json.exists() and not cal_json.with_suffix(".csv").exists())
        check("her gaze model is gone", not model_file.exists())
        check("her website previews are gone",
              not any((Path(DATA_DIR) / "previews").glob("cap_*.json")))
        check("bob is untouched", client.get("/api/auth/me", headers=bob).status_code == 200)

        # ==============================================================
        print("\n6. slow handlers don't run on the event loop")
        for name, fn in [("render capture", render_routes.capture),
                         ("create session", session_routes.create_session),
                         ("link calibration", session_routes.link_calibration),
                         ("delete session", session_routes.delete_session),
                         ("signup", auth_routes.signup), ("login", auth_routes.login),
                         ("change password", auth_routes.change_password),
                         ("delete account", auth_routes.delete_me),
                         ("train gaze model", gaze_routes.train),
                         ("complete calibration", calibration_routes.complete_calibration)]:
            check(f"{name} is a plain def (threadpool)", not inspect.iscoroutinefunction(fn))

        # ==============================================================
        print("\n7. the AI investigator in a real report")
        import llm_client
        from types import SimpleNamespace

        class ScriptedClaude:
            """Agents 1-3 fail (rule output); the investigator looks at the page
            and heatmap, then submits a finding built from the real metrics."""

            def __init__(self):
                self.tool_calls = []
                self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

            def _create(self, **kw):
                if "tools" not in kw:
                    raise RuntimeError("structured calls not scripted")
                self.tool_calls.append({**kw, "messages": list(kw["messages"])})
                turn = len(self.tool_calls)
                block = lambda i, n, a: SimpleNamespace(type="tool_use", id=f"t{turn}{i}", name=n, input=a)  # noqa: E731
                if turn == 1:
                    return SimpleNamespace(stop_reason="tool_use", content=[
                        block(0, "list_elements", {}), block(1, "view_page", {}),
                        block(2, "view_heatmap", {})])
                if turn == 2:
                    results = kw["messages"][-1]["content"]
                    listing = json.loads(results[0]["content"])
                    top = max(listing["elements"], key=lambda e: e["dwell_pct"])
                    self.saw_images = [isinstance(r["content"], list) for r in results[1:]]
                    return SimpleNamespace(stop_reason="tool_use", content=[block(0, "submit_findings", {
                        "findings": [{
                            "element_id": top["element_id"],
                            "title": f"{top['label']} dominates the page",
                            "explanation": f"The {top['label']} held {top['dwell_pct']}% of all gaze, "
                                           f"more than any other part of the form.",
                            "explanation_claims": [{"element_id": top["element_id"],
                                                    "metric": "dwell_pct", "value": top["dwell_pct"]}],
                            "severity": "High", "heuristic": "Visual hierarchy",
                            "recommendation": f"Reduce the visual weight of the {top['label']} "
                                              f"with a lighter background and 16px less padding.",
                            "recommendation_claims": []}]})])
                return SimpleNamespace(stop_reason="end_turn", content=[])

        claude = ScriptedClaude()
        llm_client.set_client(claude, "anthropic")
        try:
            carol, carol_id = signup("carol@example.com")
            carol_cal = calibrate(carol_id, seed=21)
            sid = client.post("/api/sessions", headers=carol, json={
                "mode": "test_ui", "ui_page": "form_page"}).json()["id"]
            # A realistic stream: 60s at 10Hz, a new short fixation every 0.4s
            # around the form, so the quality gate lets the agents run.
            spots = [(0.3, 0.2), (0.5, 0.35), (0.5, 0.5), (0.5, 0.65), (0.35, 0.8), (0.7, 0.3)]
            busy = [{"timestamp": i * 0.1, "x": spots[(i // 4) % len(spots)][0],
                     "y": spots[(i // 4) % len(spots)][1], "valid": True, "confidence": 1.0}
                    for i in range(600)]
            rep = record_and_finish(carol, sid, carol_cal, gaze=busy)
        finally:
            llm_client.reset_client()
        agentic = rep["pipeline_result"].get("agentic") or {}
        check("the investigator ran inside the real pipeline",
              agentic.get("enabled") and agentic.get("stopped") == "finished")
        check("it was shown the real page screenshot and the gaze heatmap",
              getattr(claude, "saw_images", None) == [True, True])
        agent_issues = [i for i in rep["pipeline_result"]["issues"] if i.get("found_by_agent")]
        check("its verified finding is in the stored report", len(agent_issues) == 1)
        check("severity capped at Medium (no rule backs it)",
              agent_issues and agent_issues[0]["severity"] in ("Medium", "Low"))
        check("its fix is in the report's recommendations",
              any(r.get("source") == "agent" for r in rep["pipeline_result"]["recommendations_kept"]))
        html = Path(rep["html_path"]).read_text(encoding="utf-8")
        check("the PDF's HTML credits five agents and the investigator",
              "Five AI agents" in html and "5 · Investigator" in html
              and "Found by the AI investigator" in html)

finally:
    render_routes.capture_page = _real_render_capture
    pipeline.capture_page = _real_pipeline_capture
    ge_training.MODEL_DIR = _saved_model_dir
    set_store(None)
    shutil.rmtree(_TMP, ignore_errors=True)

print(f"\n{'=' * 40}\n{passed} passed, {failed} failed\n{'=' * 40}")
if failed:
    raise SystemExit(1)
