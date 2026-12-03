"""
test_investigator.py

Run with: python test_investigator.py   (from inside backend/agents)

Agent 5, the investigator, driven by scripted fake models (no network):

    1. The tool loop: tools run on the real session, results go back to the
       model, images are attached, thinking blocks are passed back unchanged.
    2. The critic decides: wrong numbers, unknown elements, findings without
       their own metrics and generic text are rejected with reasons; the
       agent revises; severity a rule doesn't back is capped at Medium.
    3. Limits: revision rounds, turns, refusals, errors, never submitting.
    4. Groq: OpenAI-style tool calls, bad JSON arguments, no images.
    5. In the pipeline: accepted findings become issues and fixes, marked as
       found by the agent; rejections reach the audit; the gate and LLM-off
       paths don't run it.
"""

import itertools
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import agent4_critic
import investigator
import llm_client
import quality_gate
from mock_sessions import ignored_cta_session
from orchestrator import run_pipeline

passed = failed = 0


def check(label, condition):
    global passed, failed
    if condition:
        passed += 1
        print(f"  PASS  {label}")
    else:
        failed += 1
        print(f"  FAIL  {label}")


S = ignored_cta_session   # product_image: 9.5s of 20s = 47.5%, 12 fixations, 4 revisits
NAMES = {"checkout_button": "Checkout button", "product_image": "Product image",
         "product_title": "Product title", "nav_bar": "Navigation"}


def finding(element_id="product_image", title="Product photo pulls attention away from buying",
            explanation="The Product image held 47.5% of all gaze and was returned to 4 times, "
                        "so the photo competes with the path to checkout.",
            claims=None, severity="Medium", recommendation="Shrink the Product image to about "
            "480px wide and place the Checkout button directly beside it.", rec_claims=None):
    return {"element_id": element_id, "title": title, "explanation": explanation,
            "explanation_claims": claims if claims is not None else [
                {"element_id": "product_image", "metric": "dwell_pct", "value": 47.5},
                {"element_id": "product_image", "metric": "revisit_count", "value": 4}],
            "severity": severity, "heuristic": "Visual hierarchy",
            "recommendation": recommendation, "recommendation_claims": rec_claims or []}


TITLE_BAD = finding(element_id="product_title", title="Title soaks up attention",
                    explanation="The Product title held 30% of gaze, more than a title needs.",
                    claims=[{"element_id": "product_title", "metric": "dwell_pct", "value": 30}],
                    recommendation="Shorten the Product title to one line of about 40 characters.")
TITLE_FIXED = finding(element_id="product_title", title="Title soaks up attention",
                      explanation="The Product title held 15% of gaze, more than a title needs.",
                      claims=[{"element_id": "product_title", "metric": "dwell_pct", "value": 15.0}],
                      recommendation="Shorten the Product title to one line of about 40 characters.")
FOOTER = finding(element_id="footer", title="Footer ignored entirely",
                 claims=[{"element_id": "footer", "metric": "dwell_pct", "value": 0}])


_ids = itertools.count(1)


def use(name, args=None):
    return SimpleNamespace(type="tool_use", id=f"tu_{next(_ids)}", name=name, input=args or {})


def text(t):
    return SimpleNamespace(type="text", text=t)


class FakeAnthropic:
    """Answers each Messages call with the next scripted turn."""

    def __init__(self, turns, structured_error=True):
        self.turns, self.calls, self.structured_error = list(turns), [], structured_error
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        if "tools" not in kw:
            # Agents 1-3: fail, so they use their rule-based output (not under test here).
            raise RuntimeError("structured calls not scripted")
        self.calls.append({**kw, "messages": list(kw["messages"])})   # snapshot: the list grows
        if not self.turns:
            return SimpleNamespace(stop_reason="end_turn", content=[text("done")])
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        if isinstance(turn, str):                       # a stop reason
            return SimpleNamespace(stop_reason=turn, content=[])
        has_tools = any(getattr(b, "type", "") == "tool_use" for b in turn)
        return SimpleNamespace(stop_reason="tool_use" if has_tools else "end_turn", content=turn)


def tool_results(call):
    """The tool_result blocks in the last user message of a call."""
    return [b for b in call["messages"][-1]["content"] if isinstance(b, dict)
            and b.get("type") == "tool_result"]


def png_file():
    from PIL import Image
    path = Path(tempfile.mkdtemp()) / "heat.png"
    Image.new("RGB", (2400, 1350), (200, 30, 30)).save(path)
    return path


# ======================================================================
print("1. the tool loop")
heat = png_file()
heat_calls = []
thinking = SimpleNamespace(type="thinking", thinking="", signature="sig")
fake = FakeAnthropic([
    [thinking, use("list_elements"), use("get_rule_findings")],
    [use("view_heatmap"), use("get_element", {"element_id": "product_image"})],
    [use("submit_findings", {"findings": [finding(severity="High"), TITLE_BAD, FOOTER]})],
    [use("submit_findings", {"findings": [TITLE_FIXED]})],
])
llm_client.set_client(fake, "anthropic")
import agent1_behavior, agent2_evaluation  # noqa: E401,E402
behavior = agent1_behavior.analyze(S, NAMES)
issues = agent2_evaluation.evaluate(behavior, S, NAMES)
inv = investigator.investigate(S, NAMES, issues, visuals={
    "page": None, "heatmap": lambda: heat_calls.append(1) or heat})

first = fake.calls[0]
check("tools are strict and the fallback is on",
      all(t.get("strict") for t in first["tools"])
      and first["betas"] == ["server-side-fallback-2026-07-01"] and first["fallbacks"] == "default")
check("the model is the configured one", first["model"] == llm_client.model_name())
second = fake.calls[1]
check("the assistant turn goes back unchanged (thinking block included)",
      second["messages"][1]["content"][0] is thinking)
results = tool_results(second)
listing = json.loads(results[0]["content"])
check("list_elements returns the real metrics",
      next(e for e in listing["elements"] if e["element_id"] == "product_image")["dwell_pct"] == 47.5)
check("both parallel tool results come back in one message", len(results) == 2)
check("get_rule_findings returns the rules' issues",
      any(i["element_id"] == "checkout_button" for i in json.loads(results[1]["content"])))
third = fake.calls[2]
image_result = tool_results(third)[0]
check("view_heatmap attaches the image (rendered on demand)",
      isinstance(image_result["content"], list) and image_result["content"][0]["type"] == "image"
      and heat_calls == [1])
from PIL import Image  # noqa: E402
import base64, io  # noqa: E401,E402
img = Image.open(io.BytesIO(base64.b64decode(image_result["content"][0]["source"]["data"])))
check("large images are downscaled before sending", max(img.size) <= investigator.MAX_IMAGE_SIDE)
detail = json.loads(tool_results(third)[1]["content"])
check("get_element includes where the eyes came from", "came_from" in detail and "went_to" in detail)

feedback = tool_results(fake.calls[3])[0]["content"]
check("rejections go back to the agent with the critic's reasons",
      "re-computed 15.00" in feedback and "not on this page" in feedback)
check("severity no rule backs is lowered, and the agent is told",
      "severity lowered to Medium" in feedback)
check("the revised finding is accepted on the second round",
      inv.rounds == 2 and inv.stopped == "finished")
accepted = {f["element_id"]: f for f in inv.accepted}
check("two findings accepted (photo + corrected title)", set(accepted) == {"product_image", "product_title"})
check("the photo finding is capped at Medium", accepted["product_image"]["severity"] == "Medium"
      and accepted["product_image"]["severity_proposed"] == "High")
check("the fixed title is no longer rejected; the dropped footer finding stays on record",
      [f["element_id"] for f in inv.rejected] == ["footer"])
check("every tool call is in the trace",
      [s["tool"] for s in inv.steps] == ["list_elements", "get_rule_findings", "view_heatmap",
                                          "get_element", "submit_findings", "submit_findings"])

# ======================================================================
print("\n2. the critic's rules for agent findings")
check("a correct finding passes", agent4_critic.check_agent_finding(finding(), S) == [])
check("an unknown element is refused",
      agent4_critic.check_agent_finding(FOOTER, S) == ["Element 'footer' is not on this page"])
p = agent4_critic.check_agent_finding(finding(claims=[
    {"element_id": "checkout_button", "metric": "ttff_s", "value": 8.4}],
    explanation="The photo is looked at instead of the Checkout button, found after 8.4s."), S)
check("a finding must cite its own element's metrics", any("itself is cited" in x for x in p))
p = agent4_critic.check_agent_finding(finding(title="Photo gets 90% of attention"), S)
check("a number in the title must match a verified claim", any("90%" in x for x in p))
p = agent4_critic.check_agent_finding(finding(recommendation="Improve the UI and enhance user experience."), S)
check("generic advice is refused", any("generic" in x for x in p))
v = agent4_critic.verify_agent_recommendation(finding(), S)
check("a fix no rule backs is kept, but only as Weak",
      v.kept and v.support == "Weak" and v.confidence <= 0.55 and v.source == "agent")
v = agent4_critic.verify_agent_recommendation(finding(element_id="checkout_button", claims=[
    {"element_id": "checkout_button", "metric": "ttff_s", "value": 8.4}]), S)
check("a fix the rules also back gets their stronger confidence", v.support == "Strong" and v.confidence >= 0.6)

# ======================================================================
print("\n3. limits and failures")
bad = {"findings": [TITLE_BAD]}
fake = FakeAnthropic([[use("submit_findings", bad)]] * 5)
llm_client.set_client(fake, "anthropic")
inv = investigator.investigate(S, NAMES, issues)
check("revisions stop after MAX_REVISIONS; the rest stays rejected",
      inv.rounds == investigator.MAX_REVISIONS + 1 and len(inv.rejected) == 1
      and inv.rejected[0]["reasons"] and inv.accepted == [])

fake = FakeAnthropic([[text("I think the photo is too big.")], [text("Still thinking.")]])
llm_client.set_client(fake, "anthropic")
inv = investigator.investigate(S, NAMES, issues)
check("a model that never submits is nudged once, then stopped",
      len(fake.calls) == 2 and inv.stopped == "finished" and inv.accepted == []
      and "submit_findings" in fake.calls[1]["messages"][-1]["content"])

fake = FakeAnthropic([[use("list_elements")]] * 40)
llm_client.set_client(fake, "anthropic")
inv = investigator.investigate(S, NAMES, issues)
check("the turn limit ends a loop that never stops", inv.stopped == "turn limit"
      and len(fake.calls) == investigator.MAX_TURNS)

fake = FakeAnthropic(["refusal"])
llm_client.set_client(fake, "anthropic")
check("a refusal ends it cleanly", investigator.investigate(S, NAMES, issues).stopped == "refusal")

fake = FakeAnthropic([[use("submit_findings", {"findings": [finding(), TITLE_BAD]})],
                      ConnectionError("network down")])
llm_client.set_client(fake, "anthropic")
inv = investigator.investigate(S, NAMES, issues)
check("an error mid-investigation keeps what was already verified",
      inv.stopped == "error: ConnectionError" and [f["element_id"] for f in inv.accepted] == ["product_image"])

fake = FakeAnthropic([[use("get_element", {"element_id": "nope"}), use("view_page")],
                      [use("submit_findings", {"findings": []})]])
llm_client.set_client(fake, "anthropic")
investigator.investigate(S, NAMES, issues, visuals={"page": None})
res = tool_results(fake.calls[1])
check("tool mistakes come back as errors the model can read",
      res[0].get("is_error") and "Known:" in res[0]["content"] and res[1].get("is_error"))

# ======================================================================
print("\n4. Groq (OpenAI-style tools)")


class FakeGroq:
    def __init__(self, turns):
        self.turns, self.calls = list(turns), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        if "tools" not in kw:
            raise RuntimeError("structured calls not scripted")
        self.calls.append({**kw, "messages": list(kw["messages"])})
        calls = [SimpleNamespace(id=f"c{i}", function=SimpleNamespace(name=n, arguments=a))
                 for i, (n, a) in enumerate(self.turns.pop(0))]
        msg = SimpleNamespace(content="", tool_calls=calls)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="tool_calls")])


groq = FakeGroq([[("list_elements", "{}"), ("get_element", "{not json")],
                 [("submit_findings", json.dumps({"findings": [finding()]}))]])
llm_client.set_client(groq, "groq")
inv = investigator.investigate(S, NAMES, issues, visuals={"heatmap": heat})
names = [t["function"]["name"] for t in groq.calls[0]["tools"]]
check("Groq gets function tools, without the image tools", "submit_findings" in names
      and "view_heatmap" not in names)
tool_msgs = [m for m in groq.calls[1]["messages"] if m["role"] == "tool"]
check("tool results go back as tool messages, bad JSON as an error",
      len(tool_msgs) == 2 and "product_image" in tool_msgs[0]["content"]
      and tool_msgs[1]["content"].startswith("ERROR"))
check("Groq investigation accepted the finding", [f["element_id"] for f in inv.accepted] == ["product_image"])

# ======================================================================
print("\n5. in the pipeline")
fake = FakeAnthropic([[use("submit_findings", {"findings": [finding(severity="High"), FOOTER]})],
                      [use("submit_findings", {"findings": []})]])
llm_client.set_client(fake, "anthropic")
result = run_pipeline(S, labels=NAMES)
agent_issue = next((i for i in result["issues"] if i["element_id"] == "product_image"), None)
check("an accepted finding becomes an issue marked as found by the agent",
      agent_issue is not None and agent_issue["found_by_agent"] and agent_issue["severity"] == "Medium")
check("its evidence is the re-checked metrics", agent_issue and "47.5% of gaze (re-checked)" in agent_issue["evidence"])
check("and its fix is in the kept recommendations, labelled as the agent's",
      any(r["element_id"] == "product_image" and r["source"] == "agent" for r in result["recommendations_kept"]))
check("rule issues are still there, not marked as the agent's",
      any(i["element_id"] == "checkout_button" and not i["found_by_agent"] for i in result["issues"]))
check("the final rejection is in the audit",
      any(a["agent"] == "Investigator" and a["element_id"] == "footer" for a in result["llm"]["audit"]))
check("the trace is in the result", result["agentic"]["enabled"] and result["agentic"]["rounds"] == 2)

fake = FakeAnthropic([[use("submit_findings", {"findings": [finding()]})]])
llm_client.set_client(fake, "anthropic")
poor = quality_gate.QualityInput(gaze_error_px=400, error_source="accuracy_check",
                                 screen_diagonal_px=1500, tracked_pct=30, total_gaze_time=20,
                                 total_fixations=20, low_confidence_elements=[])
result = run_pipeline(S, quality=poor, labels=NAMES)
check("unreliable gaze: the investigator doesn't run", fake.calls == [] and result["issues"] == []
      and "not reliable" in result["agentic"]["stopped"])

llm_client.set_client(None)
result = run_pipeline(S, labels=NAMES)
check("no LLM: no investigation, report unchanged",
      result["agentic"]["enabled"] is False and not any(i["found_by_agent"] for i in result["issues"]))

llm_client.reset_client()
print(f"\n{'=' * 40}\n{passed} passed, {failed} failed\n{'=' * 40}")
if failed:
    sys.exit(1)
