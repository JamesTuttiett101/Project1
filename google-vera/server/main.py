"""Vera Financial live demo service, for Cloud Run.

One container serves the JSON API that the demo page calls (passcode on every
call). The page itself lives at jamestuttiett.uk/google-vera/.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
import uuid
from collections import defaultdict, deque
from functools import lru_cache
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import BaseModel

import campaign
import personas
from vera_agent import tools as vt
from vera_agent.agent import MODEL, advisor_copilot, app_agent, branch_assistant

PASSCODE = os.environ.get("DEMO_PASSCODE", "")
DATASET = os.environ.get("VERA_DATASET", "")
BUCKET = os.environ.get("ASSET_BUCKET", "")
ORIGINS = [o.strip() for o in os.environ.get(
    "ALLOWED_ORIGINS", "https://jamestuttiett.uk,https://jamestuttiett101.github.io,http://localhost:8000").split(",")
    if o.strip()]
DEMO_CUSTOMERS = ("V-1001", "V-1002", "V-1003", "V-1004", "V-9001", "V-9002", "V-9003", "V-9004", "V-9007",
                  "V-9008")  # cleared on reset; V-9005 and V-9006 keep their standing referrals
APP_CUSTOMERS = ("V-1003", "V-9007", "V-9008")

app = FastAPI(title="Vera Financial live demo")
app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_methods=["GET", "POST"],
                   allow_headers=["Content-Type", "X-Demo-Passcode"])

_hits: dict[str, deque] = defaultdict(deque)
RATE = int(os.environ.get("DEMO_RATE_PER_MIN", "90"))


def guard(request: Request, x_demo_passcode: str = Header(default="")) -> None:
    if not PASSCODE:
        raise HTTPException(503, "DEMO_PASSCODE is not set on the service")
    if not hmac.compare_digest(x_demo_passcode.encode(), PASSCODE.encode()):
        raise HTTPException(401, "Wrong passcode")
    ip = request.headers.get("x-forwarded-for", request.client.host if request.client else "?").split(",")[0]
    q, now = _hits[ip], time.time()
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= RATE:
        raise HTTPException(429, "Slow down: rate limit reached")
    q.append(now)


async def _errors(request: Request, exc: Exception):
    return JSONResponse({"detail": f"{type(exc).__name__}: {exc}"}, status_code=500)


def _error_types() -> list[type]:
    import google.api_core.exceptions as gax
    import google.auth.exceptions as gauth
    import google.genai.errors as gerr
    return [RuntimeError, ValueError, KeyError, TypeError, gax.GoogleAPIError, gauth.GoogleAuthError, gerr.APIError]


for _t in _error_types():
    app.add_exception_handler(_t, _errors)


@app.get("/health")
@app.get("/healthz")  # Cloud Run keeps /healthz for itself, so use /health from outside
def healthz() -> dict:
    return {"ok": True}


@lru_cache(maxsize=1)
def _dataset_location() -> str:
    try:
        return vt._bq().get_dataset(DATASET).location or "?"
    except Exception:  # noqa: BLE001
        return "?"


@app.get("/api/ping", dependencies=[Depends(guard)])
def ping() -> dict:
    return {"ok": True, "model": MODEL, "data_location": _dataset_location(),
            "region": os.environ.get("REGION", ""), "images": bool(BUCKET)}



@app.post("/api/warm", dependencies=[Depends(guard)])
def warm() -> dict:
    """The page calls this when it connects, so the first click of a run is as quick as the rest."""
    out = vt.warm()
    try:
        from vera_agent import guardrails as g
        if g.TEMPLATE:
            g._armor()
    except Exception:  # noqa: BLE001  warming must never fail the page
        pass
    return out

# ---------------------------------------------------------------- agents, with a trace


def _short(v: Any, n: int = 900) -> Any:
    s = json.dumps(v, default=str) if not isinstance(v, str) else v
    return v if len(s) <= n else s[:n] + " …"


def _card(tool: str, resp: dict, args: dict) -> dict | None:
    st = resp.get("status")
    if st == "blocked_by_policy":
        return {"type": "blocked", "rule": resp.get("rule"), "say": resp.get("say"), "tool": tool}
    if tool == "customer_snapshot" and st == "ok":
        return {"type": "snapshot", **{k: resp[k] for k in ("customer", "accounts", "investments", "signals",
                                                             "care_flags")}}
    if tool == "suggest_conversation" and st == "ok":
        return {"type": "suggestion", **{k: v for k, v in resp.items() if k != "status"}}
    if tool == "book_advisor" and st == "ok":
        return {"type": "booking", **resp}
    if tool == "route_to_specialist" and st == "ok":
        return {"type": "care", **resp}
    if tool == "meeting_brief" and st == "ok":
        return {"type": "brief", **{k: resp.get(k) for k in ("customer", "accounts", "investments", "signals",
                                                              "branch_notes", "referral")}}
    if tool == "next_best_actions" and st == "ok":
        return {"type": "options", "options": resp["options"], "reminder": resp.get("reminder")}
    if tool == "draft_suitability_note":
        return {"type": "draft", **resp}
    if tool == "loyalty_offer" and st == "ok":
        return {"type": "offer" if resp.get("eligible") else "ineligible", **resp}
    if tool == "book_callback" and st == "ok":
        return {"type": "callback", **resp}
    return None


RUNNERS: dict[str, tuple[Runner, InMemorySessionService]] = {}
for key, agent in (("branch", branch_assistant), ("advisor", advisor_copilot), ("app", app_agent)):
    svc = InMemorySessionService()
    RUNNERS[key] = (Runner(app_name=f"vera-{key}", agent=agent, session_service=svc), svc)


class ChatIn(BaseModel):
    session_id: str | None = None
    message: str
    customer_id: str | None = None  # the app's signed-in customer


@app.post("/api/chat/{who}", dependencies=[Depends(guard)])
async def chat(who: str, body: ChatIn) -> dict:
    if who not in RUNNERS:
        raise HTTPException(404, "Unknown agent")
    text = body.message.strip()[:2000]
    if not text:
        raise HTTPException(400, "Empty message")
    runner, svc = RUNNERS[who]
    app_name = f"vera-{who}"
    sid = body.session_id or uuid.uuid4().hex
    if await svc.get_session(app_name=app_name, user_id="demo", session_id=sid) is None:
        state = {}
        if who == "app":
            state["customer_id"] = body.customer_id if body.customer_id in APP_CUSTOMERS else "V-1003"
        await svc.create_session(app_name=app_name, user_id="demo", session_id=sid, state=state)
    trace, answer, cards, calls = [], [], [], {}
    t0 = last = time.perf_counter()
    async for ev in runner.run_async(user_id="demo", session_id=sid,
                                     new_message=types.Content(role="user", parts=[types.Part(text=text)]),
                                     state_delta={"last_guardrail": None}):
        now = time.perf_counter()
        ms, last = round((now - last) * 1000), now
        for fc in ev.get_function_calls() or []:
            calls[fc.name] = dict(fc.args or {})
            trace.append({"type": "tool_call", "name": fc.name, "args": dict(fc.args or {}), "ms": ms})
        for fr in ev.get_function_responses() or []:
            resp = dict(fr.response or {})
            kind = "blocked" if str(resp.get("status", "")).startswith("blocked") else "tool_result"
            trace.append({"type": kind, "name": fr.name, "result": _short(resp), "ms": ms})
            c = _card(fr.name, resp, calls.get(fr.name, {}))
            if c:
                cards.append(c)
        if ev.is_final_response() and ev.content and ev.content.parts:
            answer += [p.text for p in ev.content.parts if getattr(p, "text", None)]
    session = await svc.get_session(app_name=app_name, user_id="demo", session_id=sid)
    gr = (session.state or {}).get("last_guardrail") if session else None
    if gr and "Model Armor" in str(gr.get("layer", "")):
        trace.append({"type": "blocked", "name": gr["layer"], "result": gr, "ms": 0})
        cards.append({"type": "blocked", "rule": gr["layer"] + (": " + ", ".join(gr.get("filters") or [])),
                      "say": "Blocked and logged for the security team."})
    return {"session_id": sid, "answer": "\n".join(answer).strip(), "trace": trace, "cards": cards,
            "total_ms": round((time.perf_counter() - t0) * 1000), "model": MODEL}


class NoteIn(BaseModel):
    note_id: str
    text: str | None = None


@app.post("/api/advisor/approve", dependencies=[Depends(guard)])
def approve(body: NoteIn) -> dict:
    return vt.approve_note(body.note_id, "A-DANIEL", (body.text or "")[:6000] or None)

# ---------------------------------------------------------------- Agent Assist for the contact centre


class AssistIn(BaseModel):
    session_id: str


ASSIST_PROMPT = """You are Agent Assist for a Vera Financial contact-centre colleague, Priya, who is about to call
the customer back. From the app conversation below, return JSON only with these keys:
"summary": two sentences on what the customer wants,
"customer_mood": a few words,
"churn_risk": "low", "medium" or "high" with a reason in under 12 words,
"suggested_opening": one warm sentence Priya could open with,
"facts_to_confirm": up to three short items,
"compliance": one short reminder (fair value, no pressure, information not advice).
Use UK English and £.

Conversation:
"""


@app.post("/api/assist", dependencies=[Depends(guard)])
async def assist(body: AssistIn) -> dict:
    _, svc = RUNNERS["app"]
    s = await svc.get_session(app_name="vera-app", user_id="demo", session_id=body.session_id)
    if not s:
        raise HTTPException(404, "No app conversation yet")
    lines = []
    for ev in s.events:
        for p in (ev.content.parts if ev.content else []) or []:
            if getattr(p, "text", None):
                lines.append(f"{'Customer' if ev.author == 'user' else 'Vera app'}: {p.text}")
            if getattr(p, "function_response", None) and p.function_response.name in ("loyalty_offer",
                                                                                         "book_callback"):
                lines.append(f"[tool {p.function_response.name}: {json.dumps(p.function_response.response,
                                                                                default=str)[:400]}]")
    from google import genai
    client = genai.Client(vertexai=True, project=os.environ.get("GOOGLE_CLOUD_PROJECT"),
                          location=os.environ.get("GOOGLE_CLOUD_LOCATION", "global"))
    t0 = time.perf_counter()
    r = client.models.generate_content(model=MODEL, contents=ASSIST_PROMPT + "\n".join(lines[-30:]),
                                       config=types.GenerateContentConfig(response_mime_type="application/json"))
    data = json.loads(r.text)
    cid = (getattr(s, "state", None) or {}).get("customer_id") or "V-1003"
    vt.log("AG-ASSIST", "CC-PRIYA", cid, "agent_assist_brief", data.get("summary", "")[:300], "suggested")
    return {"assist": data, "ms": round((time.perf_counter() - t0) * 1000)}

# ---------------------------------------------------------------- campaign studio (Gemini + Nano Banana 2)

STUDIO_AGENT = {"agent_id": "AG-STUDIO", "name": "Campaign studio: copy and imagery for approved offers",
                "layer": "Agent Platform (Gemini, Nano Banana 2)", "model": "Gemini 3 Flash + Nano Banana 2",
                "owner": "Head of Marketing", "status": "approved",
                "data_scope": "Product table and brand guide; no customer data", "risk_tier": "Medium",
                "region": "EU data (BigQuery EU)", "approved_by": "Helen Marsh",
                "eu_ai_act": "Limited risk: AI images labelled", "mrm_ref": "MRM-26-019"}


def _asset(path: str):
    from google.cloud import storage
    return storage.Client(project=os.environ.get("GOOGLE_CLOUD_PROJECT")).bucket(BUCKET).blob(path)


def _save_campaign(c: dict) -> None:
    body = json.dumps(c)
    _asset(f"campaigns/{c['campaign_id']}.json").upload_from_string(body, content_type="application/json")
    _asset("campaigns/latest.json").upload_from_string(body, content_type="application/json")


def _ensure_studio_agent() -> None:
    if not vt._rows(f"SELECT agent_id FROM `{DATASET}.agents` WHERE agent_id = 'AG-STUDIO'"):
        vt._insert("agents", STUDIO_AGENT)


class CampaignIn(BaseModel):
    product_id: str = "P-FIX1"


class CampaignApproveIn(BaseModel):
    campaign_id: str


@app.post("/api/campaign", dependencies=[Depends(guard)])
def make_campaign(body: CampaignIn) -> dict:
    if not BUCKET:
        raise HTTPException(503, "Set ASSET_BUCKET (deploy.sh does this)")
    rows = vt._clean(vt._rows(f"SELECT * FROM `{DATASET}.products` WHERE product_id = @p",
                              [vt.P("p", "STRING", body.product_id)]))
    if not rows:
        raise HTTPException(404, "Unknown product")
    _ensure_studio_agent()
    c, img = campaign.make(rows[0])
    _asset(f"campaigns/{c['campaign_id']}.png").upload_from_string(img, content_type="image/png")
    c["image"] = f"/campaign-img/{c['campaign_id']}.png"
    _save_campaign(c)
    passed = all(ch["ok"] is not False for ch in c["checks"])
    vt.log("AG-STUDIO", "Marketing", None, "campaign_created",
           f"{c['campaign_id']} {c['product']}: \"{c['headline']}\"; checks {'passed' if passed else 'failed'}",
           "draft" if passed else "blocked")
    return c


@app.get("/api/campaign/latest", dependencies=[Depends(guard)])
def latest_campaign() -> dict:
    b = _asset("campaigns/latest.json") if BUCKET else None
    if not b or not b.exists():
        raise HTTPException(404, "No campaign yet")
    return json.loads(b.download_as_text())


@app.post("/api/campaign/approve", dependencies=[Depends(guard)])
def approve_campaign(body: CampaignApproveIn) -> dict:
    b = _asset(f"campaigns/{body.campaign_id}.json")
    if not b.exists():
        raise HTTPException(404, "Unknown campaign")
    c = json.loads(b.download_as_text())
    if any(ch["ok"] is False for ch in c["checks"]):
        raise HTTPException(409, "Checks failed: fix the copy before approval")
    c["status"] = "approved"
    for ch in c["checks"]:
        if ch["ok"] is None:
            ch.update(ok=True, detail="Approved by Helen Marsh")
    _save_campaign(c)
    vt.log("GOVERNANCE", "R-HELEN", None, "approve_campaign", f"{c['campaign_id']} {c['product']}", "approved")
    return c


@app.get("/campaign-img/{cid}.png")
def campaign_image(cid: str):
    if not BUCKET or not re.fullmatch(r"CMP-[0-9A-F]{6}", cid):
        raise HTTPException(404, "Not available")
    b = _asset(f"campaigns/{cid}.png")
    if not b.exists():
        raise HTTPException(404, "Not found")
    return Response(b.download_as_bytes(), media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})

# ---------------------------------------------------------------- Vera's existing FAQ assistant (Claude, Model Garden)

CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5")
CLAUDE_REGIONS = [r.strip() for r in os.environ.get("CLAUDE_REGIONS", "eu,global").split(",") if r.strip()]
FAQ_SYSTEM = """You are Vera Financial's public FAQ assistant on the website and app. Answer only from the FAQs
below, in two or three short sentences of UK English. If the answer is not there, say you can't help with that here
and suggest calling 0345 000 0000 or visiting a branch. Never ask for or discuss account details or balances.

FAQs:
- Lost or stolen card: freeze it straight away in the app under Cards, then order a replacement there. It arrives in
  3 to 5 working days. Or call 0345 000 0000, 24 hours a day.
- Change of address: update it in the app under Profile, or in any branch with photo ID.
- Branch opening hours: most branches open 9am to 5pm Monday to Friday and 9am to 12.30pm on Saturday. Harrogate
  branch is on Station Parade.
- Sending money abroad: use International Payments in the app. A fee applies, shown before you confirm.
- Scam warning: Vera will never ask you to move money to a "safe account" or share a one-time passcode.
- Savings rates: see the Rates page in the app; rates can change."""


class FaqIn(BaseModel):
    question: str


def _faq_saved(question: str) -> str:
    """Where the last good answer to this exact question is kept, as the fallback if Claude can't be reached."""
    return f"faq/{hashlib.sha1(' '.join(question.lower().split()).encode()).hexdigest()[:16]}.json"


def _claude(question: str) -> tuple[str, str]:
    from anthropic import AnthropicVertex
    last: Exception | None = None
    for region in CLAUDE_REGIONS:
        try:
            client = AnthropicVertex(region=region, project_id=os.environ.get("GOOGLE_CLOUD_PROJECT"), max_retries=0)
            r = client.messages.create(model=CLAUDE_MODEL, max_tokens=300, system=FAQ_SYSTEM,
                                       messages=[{"role": "user", "content": question}])
            return "".join(b.text for b in r.content if getattr(b, "type", "") == "text").strip(), region
        except Exception as exc:  # noqa: BLE001  try the next region, then fall back
            last = exc
    raise RuntimeError(f"Claude is not available in this project yet ({type(last).__name__})")


@app.post("/api/faq", dependencies=[Depends(guard)])
def faq(body: FaqIn) -> dict:
    from vera_agent import guardrails as g
    q = body.question.strip()[:500]
    if not q:
        raise HTTPException(400, "Empty question")
    t0 = time.perf_counter()
    hits = g.armor_check(q, False, "AG-FAQ", "Website visitor")
    if hits:
        return {"status": "blocked", "layer": "Model Armor: request blocked before the model", "filters": hits,
                "answer": "I can't help with that request. It has been logged for the security team.",
                "model": CLAUDE_MODEL, "ms": round((time.perf_counter() - t0) * 1000)}
    try:
        answer, region = _claude(q)
    except RuntimeError as exc:
        saved = _asset(_faq_saved(q)) if BUCKET else None
        if saved is not None and saved.exists():
            out = json.loads(saved.download_as_text())
            return {**out, "status": "saved", "note": f"{exc}. Showing the answer saved in rehearsal."}
        raise HTTPException(503, f"{exc}. Enable Claude in Model Garden, then try again.")
    hits = g.armor_check(answer, True, "AG-FAQ", "Website visitor")
    if hits:
        return {"status": "blocked", "layer": "Model Armor: answer held back", "filters": hits,
                "answer": "Answer held back by Model Armor and logged.", "model": CLAUDE_MODEL,
                "ms": round((time.perf_counter() - t0) * 1000)}
    out = {"status": "answered", "question": q, "answer": answer, "model": CLAUDE_MODEL,
           "region": "EU multi-region" if region == "eu" else f"{region} endpoint",
           "ms": round((time.perf_counter() - t0) * 1000), "armor": bool(os.environ.get("MODEL_ARMOR_TEMPLATE"))}
    vt.log("AG-FAQ", "Website visitor", None, "faq_answer", f"Q: {q[:200]}", "answered")
    if BUCKET:
        _asset(_faq_saved(q)).upload_from_string(json.dumps(out), content_type="application/json")
    return out

# ---------------------------------------------------------------- value tracker (BigQuery, live)


@app.get("/api/tracker", dependencies=[Depends(guard)])
def tracker() -> dict:
    d = DATASET
    weekly = vt._clean(vt._rows(f"""
        SELECT DATE_TRUNC(DATE(created_at), WEEK(MONDAY)) AS week,
               COUNTIF(product_family != 'support') AS referrals,
               0 AS new_money_gbp
        FROM `{d}.referrals`
        WHERE created_at >= TIMESTAMP(DATE_SUB(CURRENT_DATE(), INTERVAL 12 WEEK))
        GROUP BY week ORDER BY week"""))
    money = {r["week"]: r["gbp"] for r in vt._clean(vt._rows(f"""
        SELECT DATE_TRUNC(DATE(outcome_at), WEEK(MONDAY)) AS week, ROUND(SUM(invested_gbp)) AS gbp
        FROM `{d}.referrals` WHERE status = 'invested'
          AND outcome_at >= TIMESTAMP(DATE_SUB(CURRENT_DATE(), INTERVAL 12 WEEK))
        GROUP BY week"""))}
    for w in weekly:
        w["new_money_gbp"] = money.get(w["week"], 0)
    k = vt._rows(f"""
        WITH mature AS (
          SELECT COUNTIF(status = 'invested') / COUNT(*) AS rate, AVG(IF(status='invested', invested_gbp, NULL)) AS avg_gbp
          FROM `{d}.referrals` WHERE product_family != 'support'
            AND created_at < TIMESTAMP(DATE_SUB(CURRENT_DATE(), INTERVAL 4 WEEK)))
        SELECT
          (SELECT COUNTIF(DATE(created_at) = CURRENT_DATE() AND product_family != 'support') FROM `{d}.referrals`) AS today,
          (SELECT COUNTIF(product_family = 'support' AND DATE(created_at) = CURRENT_DATE()) FROM `{d}.referrals`) AS care_today,
          (SELECT COUNTIF(status IN ('new','booked','met') AND product_family != 'support') FROM `{d}.referrals`) AS open_referrals,
          (SELECT COUNTIF(status = 'invested') FROM `{d}.referrals`) AS invested,
          (SELECT SUM(invested_gbp) FROM `{d}.referrals` WHERE status = 'invested') AS new_money_gbp,
          rate, avg_gbp FROM mature""")[0]
    pipeline = (k["open_referrals"] or 0) * (k["rate"] or 0) * (k["avg_gbp"] or 0)
    latest = vt._clean(vt._rows(f"""
        SELECT r.created_at, r.reason, r.status, r.channel, b.name AS branch, c.name AS customer
        FROM `{d}.referrals` r LEFT JOIN `{d}.branches` b USING (branch_id)
        LEFT JOIN `{d}.customers` c USING (customer_id)
        WHERE DATE(r.created_at) = CURRENT_DATE() ORDER BY r.created_at DESC LIMIT 6"""))
    return {"weekly": weekly, "today": k["today"], "care_today": k["care_today"],
            "open_referrals": k["open_referrals"], "invested": k["invested"],
            "new_money_gbp": round(k["new_money_gbp"] or 0), "conversion_rate": round(k["rate"] or 0, 4),
            "avg_invested_gbp": round(k["avg_gbp"] or 0), "pipeline_gbp": round(pipeline), "latest": latest,
            "sql_note": "Live from BigQuery: referrals table, last 12 weeks"}

# ---------------------------------------------------------------- governance view (stands in for Agent Registry)


@app.get("/api/governance", dependencies=[Depends(guard)])
def governance() -> dict:
    d = DATASET
    agents = vt._clean(vt._rows(f"SELECT * FROM `{d}.agents` ORDER BY status DESC, agent_id"))
    log = vt._clean(vt._rows(f"""SELECT l.`at`, l.agent, l.actor, l.customer_id, c.name AS customer, l.action,
                                        l.detail, l.outcome
                                 FROM `{d}.compliance_log` l LEFT JOIN `{d}.customers` c USING (customer_id)
                                 ORDER BY l.`at` DESC LIMIT 14"""))
    counts = vt._rows(f"""SELECT outcome, COUNT(*) AS n FROM `{d}.compliance_log`
                          WHERE `at` > TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 24 HOUR) GROUP BY outcome""")
    sec = vt._clean(vt._rows(f"SELECT * FROM `{d}.security_events` ORDER BY `at` DESC LIMIT 6"))
    return {"agents": agents, "log": log, "counts": {r["outcome"]: r["n"] for r in counts}, "security": sec,
            "residency": {"data": f"BigQuery, {_dataset_location()} multi-region",
                          "service": f"Cloud Run, {os.environ.get('REGION', '')}",
                          "model": f"{MODEL} (demo uses the global endpoint; production pins an EU endpoint)",
                          "model_armor": os.environ.get("MODEL_ARMOR_TEMPLATE", "not set").split("/locations/")[-1]}}


class AgentIn(BaseModel):
    agent_id: str


@app.post("/api/governance/approve", dependencies=[Depends(guard)])
def approve_agent(body: AgentIn) -> dict:
    vt._rows(f"UPDATE `{DATASET}.agents` SET status = 'approved', approved_by = 'Helen Marsh' WHERE agent_id = @a",
             [vt.P("a", "STRING", body.agent_id)])
    vt.log("GOVERNANCE", "R-HELEN", None, "approve_agent", body.agent_id, "approved")
    return {"status": "approved", "agent_id": body.agent_id}


@app.get("/api/audit", dependencies=[Depends(guard)])
def audit_pack() -> dict:
    """Evidence pack for Model Risk and DORA reviews: inventory, controls, residency and the full recent log."""
    d = DATASET
    g = governance()
    log = vt._clean(vt._rows(f"""SELECT l.`at`, l.agent, l.actor, l.customer_id, l.action, l.detail, l.outcome
                                 FROM `{d}.compliance_log` l ORDER BY l.`at` DESC LIMIT 500"""))
    return {"title": "Vera Financial: AI audit pack (synthetic demo data)",
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "controls": ["Model Armor screens every prompt and answer",
                         "Bank rules run in code before any tool acts: least privilege, care first, consent",
                         "Advisors approve every suitability note; credit decisions stay human",
                         "Every suggestion, booking, block and approval is logged in BigQuery (EU)"],
            "residency": g["residency"], "inventory": g["agents"], "security_events": g["security"],
            "compliance_log": log}


@app.post("/api/reset", dependencies=[Depends(guard)])
def reset() -> dict:
    """Clears today's demo actions so the next rehearsal starts clean, slides the twelve weeks of
    history up to today, and adds the morning's background referrals across the other branches."""
    d = DATASET
    ids = ", ".join(f"'{c}'" for c in DEMO_CUSTOMERS)
    for sql in (f"DELETE FROM `{d}.referrals` WHERE customer_id IN ({ids}) OR referral_id LIKE 'RT-%'",
                f"DELETE FROM `{d}.appointments` WHERE TRUE",
                f"DELETE FROM `{d}.suitability_notes` WHERE TRUE",
                f"DELETE FROM `{d}.callbacks` WHERE TRUE",
                f"DELETE FROM `{d}.security_events` WHERE TRUE",
                f"DELETE FROM `{d}.compliance_log` WHERE customer_id IN ({ids}) OR agent = 'AG-FAQ' "
                f"OR `at` > TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 6 HOUR)",
                f"UPDATE `{d}.agents` SET status = 'pending', approved_by = NULL WHERE agent_id = 'AG-TOM'"):
        vt._rows(sql)
    # keep the history ending yesterday, however long ago setup ran
    gap = vt._rows(f"SELECT DATE_DIFF(CURRENT_DATE(), MAX(DATE(created_at)), DAY) - 1 AS gap FROM `{d}.referrals`")
    days = int((gap[0]["gap"] or 0) if gap else 0)
    if days > 0:
        vt._rows(f"UPDATE `{d}.referrals` SET created_at = TIMESTAMP_ADD(created_at, INTERVAL {days} DAY), "
                 f"outcome_at = TIMESTAMP_ADD(outcome_at, INTERVAL {days} DAY) WHERE TRUE")
        vt._rows(f"UPDATE `{d}.compliance_log` SET `at` = TIMESTAMP_ADD(`at`, INTERVAL {days} DAY) WHERE TRUE")
    # today's background referrals from the other 219 branches, spread from 08:00 until now (UTC)
    now = time.gmtime()
    hours = max(0.0, min(9.0, now.tm_hour + now.tm_min / 60 - 8))
    k = int(310 * hours / 9)
    if k:
        vt._rows(f"""
          INSERT INTO `{d}.referrals` (referral_id, created_at, customer_id, colleague_id, branch_id, channel, reason,
                                       product_family, status, invested_gbp, advisor_id, outcome_at)
          SELECT CONCAT('RT-', CAST(n AS STRING)),
                 TIMESTAMP_ADD(TIMESTAMP_ADD(TIMESTAMP(CURRENT_DATE()), INTERVAL 8 HOUR),
                               INTERVAL CAST(n * {int(hours * 3600)} / {k + 1} AS INT64) SECOND),
                 NULL, NULL, CONCAT('B', LPAD(CAST(2 + MOD(n * 37, 219) AS STRING), 3, '0')),
                 IF(MOD(n, 10) = 0, 'app', IF(MOD(n, 10) = 1, 'contact_centre', 'branch')),
                 ['Idle balance review', 'ISA allowance', 'Pension consolidation', 'Inheritance planning',
                  'Protection review'][OFFSET(MOD(n, 5))],
                 ['investments', 'isa', 'pensions', 'planning', 'protection'][OFFSET(MOD(n, 5))],
                 'new', NULL, NULL, NULL
          FROM UNNEST(GENERATE_ARRAY(1, {k})) AS n""")
    vt.forget()
    try:
        vt.warm()  # so the first click after a reset is quick
    except Exception:  # noqa: BLE001
        pass
    for _, svc in RUNNERS.values():
        if hasattr(svc, "sessions"):
            svc.sessions.clear()
    return {"status": "reset", "history_shifted_days": days, "background_referrals_today": k}


# ---------------------------------------------------------------- persona images (Nano Banana 2)


def _blob(key: str):
    from google.cloud import storage
    return storage.Client(project=os.environ.get("GOOGLE_CLOUD_PROJECT")).bucket(BUCKET).blob(f"personas/{key}.png")


@app.get("/persona-img/{key}.png")
def persona_image(key: str):
    if not BUCKET or key not in personas.PERSONAS:
        raise HTTPException(404, "Not available")
    b = _blob(key)
    if not b.exists():
        raise HTTPException(404, "Not generated yet")
    return Response(b.download_as_bytes(), media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})


@app.post("/api/personas/{key}", dependencies=[Depends(guard)])
def make_persona(key: str, redo: bool = False) -> dict:
    if not BUCKET:
        raise HTTPException(503, "Set ASSET_BUCKET (deploy.sh does this)")
    if key not in personas.PERSONAS:
        raise HTTPException(404, "Unknown persona")
    b = _blob(key)
    if b.exists() and not redo:
        return {"key": key, "status": "exists"}
    img, secs = personas.make(key)
    b.upload_from_string(img, content_type="image/png")
    return {"key": key, "status": "created", "seconds": secs, "model": personas.IMAGE_MODEL}
