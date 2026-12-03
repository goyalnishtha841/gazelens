"""
investigator.py

Agent 5, the investigator: the agentic step of the chain.

Agents 1-3 apply fixed rules (with optional LLM wording). They only ever see
what the rules were written to look for. The investigator is an LLM agent
that explores the session itself with tools -- the per-element metrics, the
order the eyes moved in, what the rules already found, and (with a vision
model) the page screenshot and the gaze heatmap -- and proposes findings the
rules missed.

It never gets the last word. Every proposal goes to the critic (Agent 4,
deterministic): each must cite metrics, every cited number is recomputed
from the raw session, and the prose may not contain numbers the claims don't
back. Rejected proposals go back to the agent with the critic's reasons, and
it may revise them -- up to MAX_REVISIONS times. Whatever still fails is
dropped and listed in the audit. Severity stays a rule decision: a finding
no rule backs is capped at "Medium".

Off unless an LLM is configured (llm_client). Any failure -- network, refusal,
running out of turns -- ends the investigation with whatever was already
verified; the rule-based report is never lost. Tests drive it with fake
clients through llm_client.set_client().

Two providers, one loop shape:
  anthropic  Messages API tool use; images are returned inside tool results.
  groq       OpenAI-style function calling; text only (no page images).
"""

import base64
import io
import json
import logging
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

import agent4_critic
import llm_client
from schemas import SessionMetrics, UXIssue

log = logging.getLogger(__name__)

MAX_TURNS = 12          # model calls in one investigation
MAX_REVISIONS = 2       # times rejected findings can be resubmitted
MAX_FINDINGS = 6        # per submission
MAX_IMAGE_SIDE = 1568   # px; larger images are downscaled before sending
TIME_BUDGET_S = 240     # stop starting new turns after this

SEVERITIES = ["Low", "Medium", "High"]

SYSTEM_PROMPT = """You are the investigator on GazeLens, a webcam eye-tracking usability tool. One person \
used a web page while their gaze was recorded; rule-based agents have already reported the problems \
their rules detect. Your job is to find what the rules MISSED: patterns in where and in what order \
the person looked that reveal a usability problem on THIS page.

Work like an analyst:
1. Call list_elements and get_rule_findings first. Look at the page and the heatmap if you can.
2. Form hypotheses, then check them with get_element and get_transitions. Prefer a few
   well-supported findings over many weak ones. Don't repeat what the rules already found.
3. Call submit_findings once with your findings (up to {max_findings}; an empty list is a valid answer
   when nothing new is supported). A checker recomputes every number you cite; if it rejects a
   finding it tells you why, and you may resubmit corrected versions of the rejected ones.

{grounding}
- Every finding must cite at least one metric of its own element in explanation_claims.
- severity: High only when the problem stops people finding or using something important.
- heuristic: the usability principle at stake, in a few words (e.g. "Visual hierarchy").
- recommendation: one concrete design change to the named element."""

CLAIM_LIST = {"type": "array", "items": llm_client.CLAIM_SCHEMA}

FINDING_SCHEMA = {
    "type": "object",
    "properties": {
        "element_id": {"type": "string"},
        "title": {"type": "string"},
        "explanation": {"type": "string"},
        "explanation_claims": CLAIM_LIST,
        "severity": {"type": "string", "enum": SEVERITIES},
        "heuristic": {"type": "string"},
        "recommendation": {"type": "string"},
        "recommendation_claims": CLAIM_LIST,
    },
    "required": ["element_id", "title", "explanation", "explanation_claims", "severity",
                 "heuristic", "recommendation", "recommendation_claims"],
    "additionalProperties": False,
}

_EMPTY = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}

TOOLS: List[dict] = [
    {"name": "list_elements",
     "description": "Every element on the page with its type, importance and gaze metrics "
                    "(dwell seconds and %, time to first look, fixations, revisits).",
     "input_schema": _EMPTY},
    {"name": "get_element",
     "description": "Full metrics for one element, plus which elements the eyes came from and went to next.",
     "input_schema": {"type": "object", "properties": {"element_id": {"type": "string"}},
                      "required": ["element_id"], "additionalProperties": False}},
    {"name": "get_transitions",
     "description": "How the eyes moved: the first part of the scanpath and the most frequent "
                    "moves between elements.",
     "input_schema": _EMPTY},
    {"name": "get_rule_findings",
     "description": "The problems the rule-based agents already reported, so you don't repeat them.",
     "input_schema": _EMPTY},
    {"name": "view_page",
     "description": "A screenshot of the page that was tested.",
     "input_schema": _EMPTY},
    {"name": "view_heatmap",
     "description": "The page with the gaze heatmap drawn over it (hot = looked at more).",
     "input_schema": _EMPTY},
    {"name": "submit_findings",
     "description": "Submit your findings for checking. Returns which were accepted and why any "
                    "were rejected.",
     "input_schema": {"type": "object",
                      "properties": {"findings": {"type": "array", "items": FINDING_SCHEMA}},
                      "required": ["findings"], "additionalProperties": False}},
]

IMAGE_TOOLS = {"view_page", "view_heatmap"}


@dataclass
class Investigation:
    """What the investigator did, for the pipeline and the audit."""
    enabled: bool = False
    accepted: List[dict] = field(default_factory=list)     # critic-approved findings
    rejected: List[dict] = field(default_factory=list)     # final rejections, with reasons
    steps: List[dict] = field(default_factory=list)        # tool calls, in order
    rounds: int = 0                                        # submit_findings calls
    stopped: str = ""                                      # why the loop ended

    def summary(self) -> dict:
        return {"enabled": self.enabled, "rounds": self.rounds, "stopped": self.stopped,
                "steps": self.steps, "accepted": self.accepted, "rejected": self.rejected}


# ----------------------------------------------------------------------
# Tools: read-only views of the session, computed here (never by the model).


def _r(x: Optional[float], nd: int = 2) -> Optional[float]:
    return None if x is None else round(float(x), nd)


class Toolbox:
    def __init__(self, session: SessionMetrics, names: Dict[str, str],
                 rule_issues: List[UXIssue], visuals: Optional[dict], vision: bool):
        self.s, self.names, self.rule_issues = session, names, rule_issues
        self.visuals, self.vision = visuals or {}, vision
        self.elements = sorted(set(session.element_type) | set(session.dwell_time))
        pairs = list(zip(session.scanpath, session.scanpath[1:], strict=False))
        self.moves = Counter((a, b) for a, b in pairs if a != b)

    def _metrics(self, eid: str) -> dict:
        s = self.s
        return {"element_id": eid, "label": self.names.get(eid, eid),
                "type": s.element_type.get(eid), "importance": s.element_importance.get(eid),
                "dwell_time_s": _r(s.dwell_time.get(eid, 0.0)), "dwell_pct": _r(s.dwell_pct(eid)),
                "ttff_s": _r(s.ttff.get(eid)), "fixation_count": s.fixation_count.get(eid, 0),
                "revisit_count": s.revisit_count.get(eid, 0)}

    def run(self, name: str, args: dict) -> tuple:
        """-> (text, image_png_or_None, is_error)"""
        s = self.s
        if name == "list_elements":
            return json.dumps({"total_gaze_time_s": _r(s.total_gaze_time),
                               "distinct_elements": len(set(s.scanpath)),
                               "elements": [self._metrics(e) for e in self.elements]}), None, False
        if name == "get_element":
            eid = (args or {}).get("element_id")
            if eid not in self.elements:
                return f"No element '{eid}'. Known: {', '.join(self.elements)}", None, True
            came = Counter(a for (a, b), n in self.moves.items() for _ in range(n) if b == eid)
            went = Counter(b for (a, b), n in self.moves.items() for _ in range(n) if a == eid)
            out = self._metrics(eid)
            out["came_from"] = dict(came.most_common(5))
            out["went_to"] = dict(went.most_common(5))
            return json.dumps(out), None, False
        if name == "get_transitions":
            return json.dumps({"scanpath_start": s.scanpath[:40], "scanpath_length": len(s.scanpath),
                               "top_moves": [{"from": a, "to": b, "count": n}
                                             for (a, b), n in self.moves.most_common(12)]}), None, False
        if name == "get_rule_findings":
            return json.dumps([{"element_id": i.element_id, "issue": i.issue, "severity": i.severity,
                                "evidence": i.evidence} for i in self.rule_issues]), None, False
        if name in IMAGE_TOOLS:
            if not self.vision:
                return "Images aren't available with this model; work from the metrics.", None, True
            png = self._image(name)
            if png is None:
                return "No image is available for this session.", None, True
            return ("Page screenshot." if name == "view_page" else
                    "Gaze heatmap over the page."), png, False
        return f"Unknown tool '{name}'", None, True

    def _image(self, name: str) -> Optional[bytes]:
        source = self.visuals.get("page" if name == "view_page" else "heatmap")
        try:
            path = source() if callable(source) else source
            if not path:
                return None
            from PIL import Image
            img = Image.open(path).convert("RGB")
            img.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=85)
            return buf.getvalue()
        except Exception as exc:        # noqa: BLE001 -- a missing image is not fatal
            log.warning("investigator could not load %s: %s", name, exc)
            return None


# ----------------------------------------------------------------------
# Checking a submission (the critic decides; this only packages the result).


class Submissions:
    def __init__(self, session: SessionMetrics, rule_issues: List[UXIssue], max_severity: str):
        self.session, self.max_severity = session, max_severity
        self.rule_elements = {i.element_id for i in rule_issues}
        self.accepted: List[dict] = []
        self.last_rejected: List[dict] = []     # this round's: decides whether to ask for a revision
        self._outstanding: Dict[str, dict] = {}  # element -> latest rejection not since fixed

    @property
    def rejected(self) -> List[dict]:
        """Rejections never fixed by a later accepted finding on the same element --
        including ones the agent dropped rather than revised."""
        return list(self._outstanding.values())

    def check(self, findings: List[dict]) -> str:
        accepted_now, rejected_now = [], []
        seen = {f["element_id"] + "::" + f["title"].lower() for f in self.accepted}
        for f in (findings or [])[:MAX_FINDINGS]:
            problems = agent4_critic.check_agent_finding(f, self.session)
            key = str(f.get("element_id")) + "::" + str(f.get("title", "")).lower()
            if key in seen:
                problems.append("Duplicate of a finding already accepted")
            if problems:
                rejected_now.append({**f, "reasons": problems})
                continue
            f = dict(f)
            f["severity_proposed"] = f["severity"]
            ceiling = self.max_severity
            if f["element_id"] not in self.rule_elements:
                # Severity is a rule decision: no rule backs this element, so
                # the agent can't call it more than Medium.
                ceiling = min(ceiling, "Medium", key=SEVERITIES.index)
            if SEVERITIES.index(f["severity"]) > SEVERITIES.index(ceiling):
                f["severity"] = ceiling
            accepted_now.append(f)
            seen.add(key)
        self.accepted += accepted_now
        self.last_rejected = rejected_now
        for f in accepted_now:
            self._outstanding.pop(str(f["element_id"]), None)
        for f in rejected_now:
            self._outstanding[str(f.get("element_id"))] = f
        lines = [f"Accepted {len(accepted_now)} finding(s)."]
        for f in accepted_now:
            if f["severity"] != f["severity_proposed"]:
                lines.append(f"- '{f['title']}': severity lowered to {f['severity']} "
                             f"(no rule finding backs a higher one).")
        if rejected_now:
            lines.append(f"Rejected {len(rejected_now)}:")
            for f in rejected_now:
                lines.append(f"- '{f.get('title')}' on {f.get('element_id')}: " + "; ".join(f["reasons"]))
        return "\n".join(lines)


# ----------------------------------------------------------------------
# Provider loops


def _image_block(png: bytes) -> dict:
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.standard_b64encode(png).decode("ascii")}}


class _Loop:
    """Shared driver: call the model, run its tools, feed results back."""

    def __init__(self, toolbox: Toolbox, subs: Submissions, inv: Investigation):
        self.toolbox, self.subs, self.inv = toolbox, subs, inv
        self.started = time.monotonic()
        self.nudged = False

    def handle(self, name: str, args: Any) -> tuple:
        """Run one tool call -> (text, png, is_error, done)."""
        if not isinstance(args, dict):
            return "Arguments must be a JSON object.", None, True, False
        self.inv.steps.append({"tool": name, "input": args if name != "submit_findings"
                               else {"findings": len(args.get("findings") or [])}})
        if name == "submit_findings":
            self.inv.rounds += 1
            report = self.subs.check(args.get("findings") or [])
            if not self.subs.last_rejected:
                return report, None, False, True
            if self.inv.rounds > MAX_REVISIONS:
                return report + "\nNo more revisions; the investigation is closed.", None, False, True
            return (report + "\nResubmit corrected versions of the rejected findings, or drop them "
                    "(submit an empty list to finish)."), None, False, False
        text, png, err = self.toolbox.run(name, args)
        return text, png, err, False

    def out_of_budget(self, turn: int) -> Optional[str]:
        if turn >= MAX_TURNS:
            return "turn limit"
        if time.monotonic() - self.started > TIME_BUDGET_S:
            return "time limit"
        return None


def _run_anthropic(client: Any, loop: _Loop, user: str) -> str:
    tools = [{**t, "strict": True} for t in TOOLS
             if loop.toolbox.vision or t["name"] not in IMAGE_TOOLS]
    messages: List[dict] = [{"role": "user", "content": user}]
    for turn in range(MAX_TURNS + 1):
        if (why := loop.out_of_budget(turn)):
            return why
        response = client.beta.messages.create(
            model=llm_client.model_name(), max_tokens=llm_client.MAX_TOKENS,
            system=loop.system, tools=tools, messages=messages,
            output_config={"effort": llm_client._effort()},
            # On a safety decline the API retries on a fallback model in the same call.
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        )
        stop = getattr(response, "stop_reason", None)
        if stop in ("refusal", "max_tokens"):
            return stop
        # The full content goes back (thinking blocks included, unchanged).
        messages.append({"role": "assistant", "content": response.content})
        calls = [b for b in response.content if getattr(b, "type", None) == "tool_use"]
        if not calls:
            if loop.nudged or loop.inv.rounds:
                return "finished"
            loop.nudged = True
            messages.append({"role": "user", "content": "Call submit_findings with your findings "
                                                        "(an empty list if none are supported)."})
            continue
        results, done = [], False
        for call in calls:
            text, png, err, finished = loop.handle(call.name, call.input)
            content = [_image_block(png), {"type": "text", "text": text}] if png else text
            results.append({"type": "tool_result", "tool_use_id": call.id,
                            "content": content, **({"is_error": True} if err else {})})
            done = done or finished
        messages.append({"role": "user", "content": results})
        if done:
            return "finished"
    return "turn limit"


def _run_groq(client: Any, loop: _Loop, user: str) -> str:
    tools = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                               "parameters": t["input_schema"]}}
             for t in TOOLS if t["name"] not in IMAGE_TOOLS]
    messages: List[dict] = [{"role": "system", "content": loop.system},
                            {"role": "user", "content": user}]
    model = llm_client.model_name()
    extra = ({"reasoning_effort": llm_client._effort(), "include_reasoning": False}
             if model.startswith("openai/gpt-oss") else {})
    for turn in range(MAX_TURNS + 1):
        if (why := loop.out_of_budget(turn)):
            return why
        response = client.chat.completions.create(
            model=model, max_completion_tokens=llm_client.MAX_TOKENS,
            messages=messages, tools=tools, tool_choice="auto", **extra)
        choice = response.choices[0]
        if getattr(choice, "finish_reason", None) == "length":
            return "max_tokens"
        msg = choice.message
        calls = list(getattr(msg, "tool_calls", None) or [])
        messages.append({"role": "assistant", "content": msg.content or "",
                         **({"tool_calls": [{"id": c.id, "type": "function",
                                             "function": {"name": c.function.name,
                                                          "arguments": c.function.arguments}}
                                            for c in calls]} if calls else {})})
        if not calls:
            if loop.nudged or loop.inv.rounds:
                return "finished"
            loop.nudged = True
            messages.append({"role": "user", "content": "Call submit_findings with your findings "
                                                        "(an empty list if none are supported)."})
            continue
        done = False
        for c in calls:
            try:
                args = json.loads(c.function.arguments or "{}")
            except json.JSONDecodeError:
                text, err, finished = "Arguments were not valid JSON.", True, False
            else:
                text, _, err, finished = loop.handle(c.function.name, args)
            messages.append({"role": "tool", "tool_call_id": c.id,
                             "content": ("ERROR: " if err else "") + text})
            done = done or finished
        if done:
            return "finished"
    return "turn limit"


# ----------------------------------------------------------------------


def investigate(session: SessionMetrics, names: Dict[str, str], rule_issues: List[UXIssue],
                visuals: Optional[Dict[str, Any]] = None, max_severity: str = "High") -> Investigation:
    """Run the investigation. Never raises; returns what was verified."""
    inv = Investigation(enabled=llm_client.enabled())
    if not inv.enabled:
        inv.stopped = "no LLM configured"
        return inv
    provider = llm_client.provider_name()
    toolbox = Toolbox(session, names, rule_issues, visuals, vision=provider == "anthropic")
    subs = Submissions(session, rule_issues, max_severity)
    loop = _Loop(toolbox, subs, inv)
    loop.system = SYSTEM_PROMPT.format(max_findings=MAX_FINDINGS, grounding=llm_client.GROUNDING_RULES)
    user = (f"Page: {session.ui_page}. Session length: {session.total_gaze_time:.1f}s of gaze across "
            f"{len(toolbox.elements)} elements. Investigate, then call submit_findings.")
    runner: Callable = _run_groq if provider == "groq" else _run_anthropic
    try:
        inv.stopped = runner(llm_client.get_client(), loop, user)
    except Exception as exc:        # noqa: BLE001 -- network, auth, bad request: keep what was verified
        log.warning("investigator stopped early: %s", exc)
        inv.stopped = f"error: {type(exc).__name__}"
    inv.accepted = subs.accepted
    inv.rejected = subs.rejected
    return inv


__all__ = ["investigate", "Investigation", "TOOLS", "MAX_TURNS", "MAX_REVISIONS"]
