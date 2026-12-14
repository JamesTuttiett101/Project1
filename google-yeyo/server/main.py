"""YeYo live demo service, for Cloud Run.

Serves three things from one container:
- /api/*      the JSON API the demo pages call (passcode on every call)
- /ucp/*, /.well-known/ucp   YeYo's UCP-style commerce front door for agents
- /a2a/concierge             YeYo's concierge agent over the A2A protocol

The web pages live on jamestuttiett.uk/google-yeyo/ (shop/ and agents/).
"""
from __future__ import annotations

import base64
import contextlib
import hmac
import os
import time
import uuid
from collections import defaultdict, deque
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from google.adk.a2a.utils.agent_to_a2a import to_a2a
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import BaseModel

import media
import personal_agent as pa
import ucp
from yeyo_agent import tools as yt
from yeyo_agent.agent import agent_concierge, root_agent

PASSCODE = os.environ.get("DEMO_PASSCODE", "")
PORT = int(os.environ.get("PORT", "8080"))
ORIGINS = [o.strip() for o in os.environ.get(
    "ALLOWED_ORIGINS", "https://jamestuttiett.uk,https://jamestuttiett101.github.io,http://localhost:8000").split(",")
    if o.strip()]
DATASET = os.environ.get("YEYO_DATASET", "")
MEMBER = os.environ.get("YEYO_MEMBER_ID", "M-1001")
BUCKET = os.environ.get("ASSET_BUCKET", "")

# YeYo's concierge for other agents, served over A2A at /a2a/concierge
a2a_app = to_a2a(agent_concierge, host="127.0.0.1", port=PORT, protocol="http", rpc_path="a2a/concierge")


@contextlib.asynccontextmanager
async def lifespan(_app):
    async with a2a_app.router.lifespan_context(a2a_app):  # builds the agent card and A2A routes
        yield


app = FastAPI(title="YeYo live demo", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_methods=["GET", "POST", "PUT"],
                   allow_headers=["Content-Type", "X-Demo-Passcode"])


@app.middleware("http")
async def agent_door(request: Request, call_next):
    """Agent-facing routes need the passcode too, except the public discovery documents."""
    path = request.url.path
    public = path.endswith("agent-card.json") or path == "/.well-known/ucp"
    if (path.startswith("/a2a") or path.startswith("/ucp")) and not public and request.method != "OPTIONS":
        if not PASSCODE or not hmac.compare_digest(request.headers.get("x-demo-passcode", "").encode(),
                                                   PASSCODE.encode()):
            return JSONResponse({"detail": "Passcode required"}, status_code=401)
    return await call_next(request)


app.include_router(ucp.router)

# ---------------------------------------------------------------- protection and errors

_hits: dict[str, deque] = defaultdict(deque)
RATE = int(os.environ.get("DEMO_RATE_PER_MIN", "60"))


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
    """Return the real error to the page (with CORS headers) so problems are easy to diagnose."""
    return JSONResponse({"detail": f"{type(exc).__name__}: {exc}"}, status_code=500)


def _error_types() -> list[type]:
    import google.api_core.exceptions as gax
    import google.auth.exceptions as gauth
    import google.genai.errors as gerr
    return [RuntimeError, ValueError, KeyError, TypeError, gax.GoogleAPIError, gauth.GoogleAuthError, gerr.APIError]


for _t in _error_types():
    app.add_exception_handler(_t, _errors)


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True}


@app.get("/api/ping", dependencies=[Depends(guard)])
def ping() -> dict:
    return {"ok": True, "model": root_agent.model, "dataset": DATASET, "region": os.environ.get("REGION", ""),
            "images": bool(BUCKET)}

# ---------------------------------------------------------------- running an agent with a trace


def _short(v: Any, n: int = 700) -> Any:
    s = str(v)
    return v if len(s) <= n else s[:n] + " …"


def _media_parts(body: "ChatIn") -> tuple[list, dict]:
    """Photos and a voice note, as parts Gemini reads natively alongside the text."""
    parts, seen = [], {}
    imgs = (body.images or [])[:4]
    for d in imgs:
        mime = d[5:d.index(";")] if d.startswith("data:") else "image/jpeg"
        raw = base64.b64decode(d.split(",", 1)[1] if d.startswith("data:") else d)
        if len(raw) > 7_000_000:
            raise HTTPException(413, "Each photo must be under 7 MB")
        parts.append(types.Part.from_bytes(data=raw, mime_type=mime))
    if imgs:
        seen["photos"] = len(imgs)
    if body.audio:
        a = body.audio
        mime = (a[5:a.index(";")] if a.startswith("data:") else body.audio_mime).split(";")[0]
        raw = base64.b64decode(a.split(",", 1)[1] if a.startswith("data:") else a)
        if len(raw) > 10_000_000:
            raise HTTPException(413, "Voice notes must be under 10 MB")
        parts.append(types.Part.from_bytes(data=raw, mime_type=mime))
        seen["voice_note"] = f"{body.audio_seconds or '?'} s, {mime}"
    return parts, seen


async def _run(runner: Runner, sessions: InMemorySessionService, app_name: str, sid: str | None,
               text: str, state: dict | None = None, media: list | None = None, seen: dict | None = None) -> dict:
    sid = sid or uuid.uuid4().hex
    if await sessions.get_session(app_name=app_name, user_id="demo", session_id=sid) is None:
        await sessions.create_session(app_name=app_name, user_id="demo", session_id=sid, state=state or {})
    trace, answer, cards = [], [], []
    if seen:
        trace.append({"type": "input", "name": "Sent to Gemini with the message", "result": seen, "ms": 0})
    t0 = last = time.perf_counter()
    async for ev in runner.run_async(user_id="demo", session_id=sid,
                                     new_message=types.Content(role="user", parts=[types.Part(text=text)] + (media or [])),
                                     state_delta={"last_guardrail": None}):
        now = time.perf_counter()
        ms, last = round((now - last) * 1000), now
        for fc in ev.get_function_calls() or []:
            trace.append({"type": "tool_call", "name": fc.name, "args": dict(fc.args or {}), "ms": ms})
        for fr in ev.get_function_responses() or []:
            resp = dict(fr.response or {})
            kind = "blocked" if str(resp.get("status", "")).startswith("blocked") else "tool_result"
            trace.append({"type": kind, "name": fr.name, "result": _short(resp), "ms": ms})
            card = _card(fr.name, resp)
            if card:
                cards.append(card)
        if ev.is_final_response() and ev.content and ev.content.parts:
            answer += [p.text for p in ev.content.parts if getattr(p, "text", None)]
    session = await sessions.get_session(app_name=app_name, user_id="demo", session_id=sid)
    st = dict(session.state or {}) if session else {}
    g = st.get("last_guardrail")
    if g and "Model Armor" in str(g.get("layer", "")):
        trace.append({"type": "blocked", "name": g["layer"], "result": g, "ms": 0})
    return {"session_id": sid, "answer": "\n".join(answer).strip(), "trace": trace, "state": st, "cards": cards,
            "total_ms": round((time.perf_counter() - t0) * 1000), "model": root_agent.model}


def _card(tool: str, resp: dict) -> dict | None:
    """Structured cards for the storefront chat, built from tool results."""
    if resp.get("status") not in ("ok", "awaiting_member_approval"):
        return None
    if tool == "search_products":
        return {"type": "products", "items": resp.get("products", [])[:3]}
    if tool == "pairs_well_with" and resp.get("products"):
        return {"type": "pairs", "items": resp["products"][:2]}
    if tool == "get_order_status":
        return {"type": "order", "order": resp.get("order"), "items": resp.get("items")}
    if tool == "prepare_checkout" and resp.get("status") == "awaiting_member_approval":
        cs = ucp.create_session(ucp.CreateSession(
            line_items=[ucp.Line(product_id=li["product_id"], size=li["size"]) for li in resp["line_items"]],
            buyer={"email": resp.get("member_email", "")}, agent={"name": "YeYo concierge"}))
        return {"type": "checkout", "session": cs}
    if tool in ("fit_advice", "impact_receipt"):
        return {"type": tool, **{k: v for k, v in resp.items() if k != "status"}}
    if tool in ("arrange_return", "reserve_item", "book_appointment", "request_repair", "handover_to_stylist"):
        return {"type": tool, **{k: v for k, v in resp.items() if k not in ("status", "written_to")}}
    return None


class ChatIn(BaseModel):
    session_id: str | None = None
    message: str = ""
    images: list[str] = []          # data URLs
    audio: str | None = None        # data URL of a voice note
    audio_mime: str = "audio/webm"
    audio_seconds: float | None = None


def _text_for(body: ChatIn) -> str:
    text = body.message.strip()[:2000]
    if not text and not body.images and not body.audio:
        raise HTTPException(400, "Empty message")
    if not text:
        text = ("(Voice note attached; listen to it.)" if body.audio else "") + \
               (" (Photo attached; look at it.)" if body.images else "")
    return text.strip()


shop_sessions = InMemorySessionService()
shop_runner = Runner(app_name="yeyo", agent=root_agent, session_service=shop_sessions)


@app.post("/api/chat", dependencies=[Depends(guard)])
async def chat(body: ChatIn) -> dict:
    text = _text_for(body)
    media, seen = _media_parts(body)
    out = await _run(shop_runner, shop_sessions, "yeyo", body.session_id, text, {"member_id": MEMBER}, media, seen)
    out.pop("state", None)
    imgs = [p for p in media if p.inline_data and str(p.inline_data.mime_type).startswith("image/")]
    if imgs:  # keep the shopper's latest photo for "See it styled"
        LAST_PHOTOS[out["session_id"]] = [(p.inline_data.data, p.inline_data.mime_type) for p in imgs[:1]]
        while len(LAST_PHOTOS) > 50:
            LAST_PHOTOS.pop(next(iter(LAST_PHOTOS)))
    out["has_photo"] = out["session_id"] in LAST_PHOTOS
    return out


# ---------------------------------------------------------------- see it styled (Nano Banana Pro)

LAST_PHOTOS: dict[str, list[tuple[bytes, str]]] = {}


class StyleIn(BaseModel):
    session_id: str | None = None
    product_ids: list[int]


@app.post("/api/visualise", dependencies=[Depends(guard)])
def visualise(body: StyleIn) -> dict:
    ids = list(dict.fromkeys(body.product_ids))[:2]
    if not ids:
        raise HTTPException(400, "Choose a piece to style")
    prods = []
    for pid in ids:
        d = yt.product_details(pid)
        if d.get("status") != "ok":
            raise HTTPException(404, f"Unknown product {pid}")
        prods.append(d["product"])
    shots = []
    if BUCKET:
        for pid in ids:
            b = _blob(pid)
            if b.exists():
                shots.append(b.download_as_bytes())
    photos = LAST_PHOTOS.get(body.session_id or "", [])
    img, prompt, secs, mode = media.styled_look(prods, photos, shots)
    return {"image": "data:image/png;base64," + base64.b64encode(img).decode(), "mode": mode, "seconds": secs,
            "model": media.IMAGE_PRO, "prompt": prompt, "used_photo": bool(photos), "packshots": len(shots),
            "products": [{"product_id": p["product_id"], "name": p["name"], "colour": p["colour"]} for p in prods]}

# ---------------------------------------------------------------- look matching (upload a photo)

LOOK_PROMPT = """You are a fashion stylist for YeYo, a minimal, premium clothing label.
Look at this photo and list each clothing item or accessory you can clearly see (at most 5).
For each, give: category (one of Outerwear, Knitwear, Shirts, T-shirts, Trousers, Dresses, Skirts,
Shoes, Accessories), line (Women, Men or Unisex, from how it is cut and styled), colour (plain
words), and a short search description a shop assistant would use, naming fabric and shape where
visible. Also give the overall style in under 12 words. Ignore people's faces and identity."""

LOOK_SCHEMA = {
    "type": "object",
    "properties": {
        "style": {"type": "string"},
        "items": {"type": "array", "items": {"type": "object", "properties": {
            "category": {"type": "string"}, "line": {"type": "string"}, "colour": {"type": "string"},
            "description": {"type": "string"}}, "required": ["category", "colour", "description"]}},
    },
    "required": ["style", "items"],
}


class LookIn(BaseModel):
    image: str          # data URL or base64
    mime_type: str = "image/jpeg"


@app.post("/api/look-match", dependencies=[Depends(guard)])
def look_match(body: LookIn) -> dict:
    """Gemini reads the photo, then each piece is matched in BigQuery."""
    import json as _json

    from google import genai
    raw = body.image.split(",", 1)[1] if body.image.startswith("data:") else body.image
    data = base64.b64decode(raw)
    if len(data) > 7_000_000:
        raise HTTPException(413, "Image too large; please use one under 7 MB")
    t0 = time.perf_counter()
    client = genai.Client(vertexai=True, project=os.environ.get("GOOGLE_CLOUD_PROJECT"), location="global")
    r = client.models.generate_content(
        model=root_agent.model,
        contents=[types.Part.from_bytes(data=data, mime_type=body.mime_type), LOOK_PROMPT],
        config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=LOOK_SCHEMA))
    look = _json.loads(r.text)
    read_ms = round((time.perf_counter() - t0) * 1000)
    trace = [{"type": "tool_call", "name": "Gemini read the image", "args": {"model": root_agent.model}, "ms": read_ms},
             {"type": "tool_result", "name": "Pieces seen", "result": look, "ms": 0}]
    matches = []
    for it in look.get("items", [])[:5]:
        q = f"{it.get('colour', '')} {it.get('description', '')}".strip()
        t1 = time.perf_counter()
        res = yt.search_products(q, max_results=2, line=it.get("line", "") if it.get("line") in ("Women", "Men") else "")
        ms = round((time.perf_counter() - t1) * 1000)
        prods = res.get("products", [])
        close = [p for p in prods if p.get("distance", 1) <= yt.MATCH_THRESHOLD]
        trace.append({"type": "tool_call", "name": "search_products", "args": {"query": q}, "ms": ms})
        trace.append({"type": "tool_result", "name": "search_products",
                      "result": _short({"best": [(p["name"], p["colour"], p["distance"]) for p in prods]}), "ms": 0})
        matches.append({"seen": it, "query": q, "products": close or prods[:1], "close_match": bool(close)})
    found = sum(1 for m in matches if m["close_match"])
    return {"style": look.get("style", ""), "matches": matches, "trace": trace,
            "summary": f"I can see {len(matches)} pieces. YeYo has a close match for {found} of them.",
            "total_ms": round((time.perf_counter() - t0) * 1000)}

# ---------------------------------------------------------------- the personal agent (agent to agent)

pa_sessions = InMemorySessionService()
pa_runner = Runner(app_name="personal", agent=pa.personal_agent, session_service=pa_sessions)


@app.post("/api/personal/chat", dependencies=[Depends(guard)])
async def personal_chat(body: ChatIn) -> dict:
    text = _text_for(body)
    media, seen = _media_parts(body)
    log: list = []
    token = pa.EXCHANGES.set(log)
    try:
        out = await _run(pa_runner, pa_sessions, "personal", body.session_id, text, None, media, seen)
    finally:
        pa.EXCHANGES.reset(token)
    pending = out["state"].get("pending_checkout")
    out["checkout"] = ucp.SESSIONS.get(pending) if pending else None
    out["exchanges"] = log
    out.pop("state", None)
    return out


class Decision(BaseModel):
    checkout_id: str
    approved: bool


@app.post("/api/checkout/decision", dependencies=[Depends(guard)])
@app.post("/api/personal/decision", dependencies=[Depends(guard)])
def personal_decision(body: Decision) -> dict:
    """The owner taps Approve or Decline on their phone. Approval returns a signed
    mandate to the agent, which presents it to YeYo to complete the order."""
    ex = []
    c = ucp.consent(body.checkout_id, ucp.Consent(approved=body.approved))
    ex.append({"kind": "Consent", "method": "POST", "path": f"/ucp/checkout-sessions/{body.checkout_id}/consent",
               "status": 200, "request": {"approved": body.approved}, "response": c,
               "note": "From the owner's phone, not the agent"})
    if not body.approved:
        return {"status": "declined", "exchanges": ex}
    done = ucp.complete(body.checkout_id, ucp.Complete(mandate=c["mandate"]))
    ex.append({"kind": "UCP", "method": "POST", "path": f"/ucp/checkout-sessions/{body.checkout_id}/complete",
               "status": 200, "request": {"mandate": c["mandate"]}, "response": _short(done)})
    return {"status": "completed", "order_id": done["order_id"], "session": done, "exchanges": ex}


@app.get("/api/stylist/feed", dependencies=[Depends(guard)])
def stylist_feed() -> dict:
    """What YeYo's stylists see: the newest activity, whichever channel it came from."""
    rows = yt._rows(f"""
      SELECT * FROM (
        SELECT 'Order' AS kind, o.order_id AS ref, m.name AS member, m.tier, o.channel,
               FORMAT('£%.0f · %s', o.total_gbp, o.status) AS detail, o.placed_at AS at
        FROM `{DATASET}.orders` o JOIN `{DATASET}.members` m USING (member_id)
        UNION ALL
        SELECT 'Hold', h.hold_id, m.name, m.tier, h.channel, CONCAT(p.name, ', ', h.size, ', 48 hours'), h.created_at
        FROM `{DATASET}.holds` h JOIN `{DATASET}.members` m USING (member_id)
        JOIN `{DATASET}.products` p USING (product_id)
        UNION ALL
        SELECT 'Return', r.return_id, m.name, m.tier, 'concierge',
               CONCAT(r.order_id, ' · collect ', CAST(r.collection_date AS STRING)), r.created_at
        FROM `{DATASET}.returns` r JOIN `{DATASET}.members` m USING (member_id)
        UNION ALL
        SELECT 'Appointment', a.appointment_id, m.name, m.tier, a.channel,
               CONCAT(a.kind, ' · ', a.slot, ' · ', a.stylist), a.created_at
        FROM `{DATASET}.appointments` a JOIN `{DATASET}.members` m USING (member_id)
        UNION ALL
        SELECT 'Handover', t.ticket_id, m.name, m.tier, t.channel, t.reason, t.created_at
        FROM `{DATASET}.handovers` t JOIN `{DATASET}.members` m USING (member_id)
      ) ORDER BY at DESC LIMIT 12""")
    return {"rows": yt._clean(rows)}

# ---------------------------------------------------------------- what the data says (CDO and stylists)

TODAY_SQL = {
    "Circle members to call": """
      SELECT m.name, m.city, m.stylist, DATE(MAX(o.placed_at)) AS last_order,
             DATE_DIFF(CURRENT_DATE(), DATE(MAX(o.placed_at)), DAY) AS days_since
      FROM `{d}.members` m JOIN `{d}.orders` o USING (member_id)
      WHERE m.tier = 'Circle' GROUP BY 1,2,3 HAVING days_since > 90 ORDER BY days_since DESC LIMIT 5""",
    "Back in stock in their size": """
      SELECT m.name, p.name AS piece, w.size, s.units, m.stylist
      FROM `{d}.wishlist` w JOIN `{d}.stock` s USING (product_id, size)
      JOIN `{d}.members` m USING (member_id) JOIN `{d}.products` p USING (product_id)
      WHERE s.units > 0 ORDER BY w.created_at DESC LIMIT 5""",
    "Holds expiring in the next 24 hours": """
      SELECT m.name, p.name AS piece, h.size, h.channel, h.expires_at
      FROM `{d}.holds` h JOIN `{d}.members` m USING (member_id) JOIN `{d}.products` p USING (product_id)
      WHERE h.expires_at BETWEEN CURRENT_TIMESTAMP() AND TIMESTAMP_ADD(CURRENT_TIMESTAMP(), INTERVAL 48 HOUR)
      ORDER BY h.expires_at LIMIT 5""",
    "Large orders arriving": """
      SELECT m.name, o.order_id, FORMAT('£%.0f', o.total_gbp) AS total, m.stylist
      FROM `{d}.orders` o JOIN `{d}.members` m USING (member_id)
      WHERE o.status IN ('Shipped', 'Processing') AND o.total_gbp >= 150 ORDER BY o.total_gbp DESC LIMIT 5""",
}


@app.get("/api/stylist/today", dependencies=[Depends(guard)])
def stylist_today() -> dict:
    """The stylists' morning list, straight from BigQuery: who to call and why."""
    out = []
    for title, sql in TODAY_SQL.items():
        q = sql.format(d=DATASET)
        out.append({"title": title, "sql": q.strip(), "rows": yt._clean(yt._rows(q))})
    return {"lists": out}


INSIGHT_SQL = {
    "unmet": """
      SELECT LOWER(query) AS request, COUNT(*) AS times, ROUND(AVG(best_distance), 2) AS avg_distance,
             COUNTIF(channel = 'agent') AS via_agents
      FROM `{d}.concierge_log`
      WHERE NOT matched AND logged_at > TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 30 DAY)
      GROUP BY 1 ORDER BY times DESC LIMIT 8""",
    "fit": """
      SELECT p.name, p.colour, COUNT(*) AS returns,
             ROUND(100 * COUNTIF(r.reason_category IN ('too small','too big','too long')) / COUNT(*)) AS fit_pct,
             APPROX_TOP_COUNT(r.reason_category, 1)[OFFSET(0)].value AS main_reason
      FROM `{d}.returns` r JOIN `{d}.products` p USING (product_id)
      GROUP BY 1,2 HAVING returns >= 3 ORDER BY returns DESC LIMIT 6""",
    "channels": """
      WITH o AS (
        SELECT o.order_id, o.total_gbp, o.status,
               CASE WHEN STARTS_WITH(o.channel, 'agent') THEN 'agents' ELSE o.channel END AS channel,
               (SELECT COUNT(*) FROM `{d}.order_items` i WHERE i.order_id = o.order_id) AS items
        FROM `{d}.orders` o WHERE o.placed_at > TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 365 DAY))
      SELECT channel, COUNT(*) AS orders, ROUND(SUM(total_gbp)) AS revenue_gbp, ROUND(AVG(total_gbp)) AS avg_order_gbp,
             ROUND(AVG(items), 2) AS items_per_order,
             ROUND(100 * COUNTIF(items > 1) / COUNT(*)) AS multi_piece_pct,
             ROUND(100 * COUNTIF(status = 'Returned') / COUNT(*), 1) AS return_rate_pct
      FROM o GROUP BY 1 ORDER BY revenue_gbp DESC""",
}
_summary_cache: dict = {}


@app.get("/api/insights", dependencies=[Depends(guard)])
def insights() -> dict:
    """What the data says across all members: unmet demand, fit returns, channel value."""
    out = {}
    for k, sql in INSIGHT_SQL.items():
        q = sql.format(d=DATASET)
        out[k] = {"sql": q.strip(), "rows": yt._clean(yt._rows(q))}
    reqs = [f"{r['request']} ({r['times']}x)" for r in out["unmet"]["rows"]]
    key = "|".join(reqs)
    if reqs and _summary_cache.get("key") != key:
        from google import genai
        client = genai.Client(vertexai=True, project=os.environ.get("GOOGLE_CLOUD_PROJECT"), location="global")
        r = client.models.generate_content(
            model=root_agent.model,
            contents=("These are requests YeYo's concierge couldn't match to anything in the collection in the "
                      "last 30 days: " + "; ".join(reqs) + ". In three short bullet points, for YeYo's product team, "
                      "name the themes and the one product to consider first. UK English, no preamble."))
        _summary_cache.update(key=key, text=r.text)
    out["summary"] = _summary_cache.get("text", "")
    return out

# ---------------------------------------------------------------- storefront data and images


@app.get("/api/shop/catalogue", dependencies=[Depends(guard)])
def catalogue() -> dict:
    rows = yt._rows(f"""SELECT p.product_id, p.name, p.line, p.category, p.colour, p.price_gbp, p.made_in,
                               p.new_in, p.traceability_pct, SUM(s.units) AS units
                        FROM `{DATASET}.products` p LEFT JOIN `{DATASET}.stock` s USING (product_id)
                        GROUP BY 1,2,3,4,5,6,7,8,9 ORDER BY p.new_in DESC, p.product_id""")
    return {"products": yt._clean(rows), "images": bool(BUCKET)}


def _blob(pid: int):
    from google.cloud import storage
    return storage.Client(project=os.environ.get("GOOGLE_CLOUD_PROJECT")).bucket(BUCKET).blob(f"products/{pid}.png")


@app.get("/shop-img/{pid}.png")
def shop_image(pid: int):
    if not BUCKET:
        raise HTTPException(404, "No image bucket")
    b = _blob(pid)
    if not b.exists():
        raise HTTPException(404, "Not generated yet")
    return Response(b.download_as_bytes(), media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@app.post("/api/shop/images/{pid}", dependencies=[Depends(guard)])
def make_image(pid: int) -> dict:
    if not BUCKET:
        raise HTTPException(503, "Set ASSET_BUCKET (deploy.sh does this)")
    b = _blob(pid)
    if b.exists():
        return {"product_id": pid, "status": "exists"}
    d = yt.product_details(pid)
    if d.get("status") != "ok":
        raise HTTPException(404, "Unknown product")
    img, secs = media.packshot(d["product"])
    b.upload_from_string(img, content_type="image/png")
    return {"product_id": pid, "status": "created", "seconds": secs}

# ---------------------------------------------------------------- live data (Chief Data Officer moment)

NEW_ID = 1029
CONTENT = ("CONCAT(name, '. ', line, ' ', category, '. Colour: ', colour, '. ', material, '. Made in ', made_in, "
           "'. ', description, ' Price £', CAST(price_gbp AS STRING))")


def _sql(action: str) -> list[str]:
    d = DATASET
    reset = [f"DELETE FROM `{d}.product_embeddings` WHERE product_id = {NEW_ID}",
             f"DELETE FROM `{d}.stock` WHERE product_id = {NEW_ID}",
             f"DELETE FROM `{d}.products` WHERE product_id = {NEW_ID}"]
    if action == "launch":
        return reset + [
            f"INSERT INTO `{d}.products` (product_id, name, line, category, colour, price_gbp, material, mill,\n"
            f"  made_in, traceability_pct, co2_kg, water_l, care, sizes, description, new_in)\n"
            f"VALUES ({NEW_ID}, 'Aurora Recycled Puffer, limited run', 'Women', 'Outerwear', 'Glacier Blue', 365,\n"
            f"  'Recycled nylon shell, recycled down fill (750 fill power)',\n"
            f"  'Recycled nylon from post-industrial waste, Taiwan', 'Lithuania', 97, 23.6, 600,\n"
            f"  'Machine wash cold, tumble dry low with dryer balls.', 'XS,S,M,L',\n"
            f"  'A limited run of 40 puffers in glacier blue, with a longer, cocooning cut and a hood. "
            f"Rated to about -15°C.', TRUE)",
            f"INSERT INTO `{d}.stock` (product_id, size, units, updated_at) VALUES\n"
            f"  ({NEW_ID}, 'XS', 8, CURRENT_TIMESTAMP()), ({NEW_ID}, 'S', 12, CURRENT_TIMESTAMP()),\n"
            f"  ({NEW_ID}, 'M', 12, CURRENT_TIMESTAMP()), ({NEW_ID}, 'L', 8, CURRENT_TIMESTAMP())",
            f"INSERT INTO `{d}.product_embeddings`\nSELECT * FROM ML.GENERATE_EMBEDDING(\n"
            f"  MODEL `{d}.embedding_model`,\n  (SELECT product_id, {CONTENT} AS content\n"
            f"   FROM `{d}.products` WHERE product_id = {NEW_ID}),\n"
            f"  STRUCT(TRUE AS flatten_json_output, 'RETRIEVAL_DOCUMENT' AS task_type))"]
    if action == "sellout":
        return [f"UPDATE `{d}.stock` SET units = 0, updated_at = CURRENT_TIMESTAMP()\n"
                f"WHERE product_id = {NEW_ID} AND size = 'S'"]
    if action == "restock":
        return [f"UPDATE `{d}.stock` SET units = 12, updated_at = CURRENT_TIMESTAMP()\n"
                f"WHERE product_id = {NEW_ID} AND size = 'S'"]
    if action == "reset":
        return reset
    raise HTTPException(404, "Unknown action")


@app.post("/api/data/{action}", dependencies=[Depends(guard)])
def data_action(action: str) -> dict:
    stmts = _sql(action)
    t0 = time.perf_counter()
    for s in stmts:
        yt._rows(s)
    shown = [s for s in stmts if not s.startswith("DELETE")] or stmts
    return {"action": action, "sql": shown, "ms": round((time.perf_counter() - t0) * 1000),
            "product": yt.check_availability(NEW_ID)}


@app.get("/api/data/product/{product_id}", dependencies=[Depends(guard)])
def data_product(product_id: int) -> dict:
    return yt.check_availability(product_id)

# ---------------------------------------------------------------- campaign media (Marketing moment)


class ImageIn(BaseModel):
    product_id: int = NEW_ID


class EditIn(BaseModel):
    turn: int = 1


def _png(b: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(b).decode()


@app.post("/api/media/image", dependencies=[Depends(guard)])
def media_image(body: ImageIn) -> dict:
    d = yt.product_details(body.product_id)
    if d.get("status") != "ok":
        raise HTTPException(404, "Launch the Aurora puffer first (BigQuery tab), or pick another product.")
    img, prompt, secs = media.hero_image(d["product"])
    return {"image": _png(img), "prompt": prompt, "seconds": secs, "model": media.IMAGE_FAST}


@app.post("/api/media/edit", dependencies=[Depends(guard)])
def media_edit(body: EditIn) -> dict:
    img, prompt, secs = media.edit_turn(body.turn)
    return {"image": _png(img), "prompt": prompt, "seconds": secs, "model": media.IMAGE_PRO}


@app.post("/api/media/video", dependencies=[Depends(guard)])
def media_video_start() -> dict:
    return {"operation": media.start_video(), "model": media.VIDEO}


@app.get("/api/media/video", dependencies=[Depends(guard)])
def media_video_status(operation: str) -> dict:
    done, video, uri = media.video_status(operation)
    out: dict[str, Any] = {"done": done}
    if video:
        out["video"] = "data:video/mp4;base64," + base64.b64encode(video).decode()
    if uri:
        out["uri"] = uri
    return out


# A2A routes are mounted last so the API routes above take precedence.
app.mount("/", a2a_app)
