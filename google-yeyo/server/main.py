"""YeYo live demo service, for Cloud Run.

Wraps the ADK agent and the demo's live steps behind a small JSON API that the
web page at jamestuttiett.uk/google-yeyo/live/ calls:

  POST /api/chat                 talk to the agent; returns the answer and a trace
  GET  /api/data/product/{id}    the product's row in BigQuery, with live stock
  POST /api/data/{launch|sellout|reset}   the Chief Data Officer's live moment
  GET  /api/data/returns         the latest rows the agent wrote
  POST /api/media/image|edit|video, GET /api/media/video   the campaign pipeline

Every /api route needs the X-Demo-Passcode header, so strangers can't spend credits.
"""
from __future__ import annotations

import base64
import hmac
import os
import time
import uuid
from collections import defaultdict, deque
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import BaseModel

from yeyo_agent.agent import root_agent
from yeyo_agent import tools as yt
import media

APP = "yeyo"
USER = "demo"
PASSCODE = os.environ.get("DEMO_PASSCODE", "")
ORIGINS = [o.strip() for o in os.environ.get(
    "ALLOWED_ORIGINS",
    "https://jamestuttiett.uk,https://jamestuttiett101.github.io,http://localhost:8000",
).split(",") if o.strip()]
DATASET = os.environ.get("YEYO_DATASET", "")

app = FastAPI(title="YeYo live demo")
app.add_middleware(
    CORSMiddleware, allow_origins=ORIGINS, allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-Demo-Passcode"],
)

sessions = InMemorySessionService()
runner = Runner(app_name=APP, agent=root_agent, session_service=sessions)

# ---------------------------------------------------------------- protection

_hits: dict[str, deque] = defaultdict(deque)
RATE = int(os.environ.get("DEMO_RATE_PER_MIN", "40"))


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
    """Return the real error to the demo page (with CORS headers), so problems are easy to diagnose."""
    from fastapi.responses import JSONResponse
    return JSONResponse({"detail": f"{type(exc).__name__}: {exc}"}, status_code=500)


def _error_types() -> list[type]:
    import google.api_core.exceptions as gax
    import google.auth.exceptions as gauth
    import google.genai.errors as gerr
    return [RuntimeError, ValueError, KeyError, TypeError, gax.GoogleAPIError,
            gauth.GoogleAuthError, gerr.APIError]


for _t in _error_types():  # specific types run inside the CORS middleware; Exception would not
    app.add_exception_handler(_t, _errors)


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True}


@app.get("/api/ping", dependencies=[Depends(guard)])
def ping() -> dict:
    return {"ok": True, "model": root_agent.model, "dataset": DATASET,
            "region": os.environ.get("K_SERVICE_REGION", os.environ.get("REGION", ""))}

# ---------------------------------------------------------------- chat


class ChatIn(BaseModel):
    session_id: str | None = None
    message: str


def _short(v: Any, n: int = 600) -> Any:
    """Trim large tool results for the trace panel."""
    s = str(v)
    return v if len(s) <= n else s[:n] + " …"


@app.post("/api/chat", dependencies=[Depends(guard)])
async def chat(body: ChatIn) -> dict:
    text = body.message.strip()[:2000]
    if not text:
        raise HTTPException(400, "Empty message")
    sid = body.session_id or uuid.uuid4().hex
    if await sessions.get_session(app_name=APP, user_id=USER, session_id=sid) is None:
        await sessions.create_session(app_name=APP, user_id=USER, session_id=sid)

    trace: list[dict] = []
    answer: list[str] = []
    t0 = time.perf_counter()
    last = t0
    async for ev in runner.run_async(
        user_id=USER, session_id=sid,
        new_message=types.Content(role="user", parts=[types.Part(text=text)]),
        state_delta={"last_guardrail": None},  # clear last turn's guardrail flag
    ):
        now = time.perf_counter()
        ms = round((now - last) * 1000)
        last = now
        for fc in ev.get_function_calls() or []:
            trace.append({"type": "tool_call", "name": fc.name, "args": dict(fc.args or {}), "ms": ms})
        for fr in ev.get_function_responses() or []:
            resp = dict(fr.response or {})
            kind = "blocked" if str(resp.get("status", "")).startswith("blocked") else "tool_result"
            trace.append({"type": kind, "name": fr.name, "result": _short(resp), "ms": ms})
        if ev.is_final_response() and ev.content and ev.content.parts:
            answer += [p.text for p in ev.content.parts if getattr(p, "text", None)]

    session = await sessions.get_session(app_name=APP, user_id=USER, session_id=sid)
    guardrail = (session.state or {}).get("last_guardrail") if session else None
    final = "\n".join(answer).strip()
    if guardrail and "Model Armor" in str(guardrail.get("layer", "")) and "Blocked by Model Armor" in final:
        trace.append({"type": "blocked", "name": guardrail["layer"], "result": guardrail, "ms": 0})
    return {"session_id": sid, "answer": final, "trace": trace,
            "total_ms": round((time.perf_counter() - t0) * 1000), "model": root_agent.model}


# ---------------------------------------------------------------- live data (CDO moment)

NEW_ID = 900001
CONTENT = ("CONCAT(name, '. Brand: ', IFNULL(brand, 'unbranded'), '. Category: ', category, "
           "'. Department: ', department, '. Price: $', CAST(retail_price AS STRING))")


def _sql_launch() -> list[str]:
    d = DATASET
    return [
        f"DELETE FROM `{d}.product_embeddings` WHERE product_id = {NEW_ID}",
        f"DELETE FROM `{d}.stock` WHERE product_id = {NEW_ID}",
        f"DELETE FROM `{d}.products` WHERE product_id = {NEW_ID}",
        f"INSERT INTO `{d}.products` (product_id, name, brand, category, department, retail_price, cost, sku)\n"
        f"VALUES ({NEW_ID}, 'Aurora Recycled Puffer Jacket, limited edition', 'YeYo Studio',\n"
        f"        'Outerwear & Coats', 'Women', 129.00, 52.00, 'YEYO-AUR-001')",
        f"INSERT INTO `{d}.stock` (product_id, units_in_stock, distribution_center_id, updated_at)\n"
        f"VALUES ({NEW_ID}, 40, 1, CURRENT_TIMESTAMP())",
        f"INSERT INTO `{d}.product_embeddings`\nSELECT * FROM ML.GENERATE_EMBEDDING(\n"
        f"  MODEL `{d}.embedding_model`,\n  (SELECT product_id, {CONTENT} AS content\n"
        f"   FROM `{d}.products` WHERE product_id = {NEW_ID}),\n"
        f"  STRUCT(TRUE AS flatten_json_output, 'RETRIEVAL_DOCUMENT' AS task_type))",
    ]


def _sql(action: str) -> list[str]:
    d = DATASET
    if action == "launch":
        return _sql_launch()
    if action == "sellout":
        return [f"UPDATE `{d}.stock` SET units_in_stock = 0, updated_at = CURRENT_TIMESTAMP()\n"
                f"WHERE product_id = {NEW_ID}"]
    if action == "restock":
        return [f"UPDATE `{d}.stock` SET units_in_stock = 40, updated_at = CURRENT_TIMESTAMP()\n"
                f"WHERE product_id = {NEW_ID}"]
    if action == "reset":
        return [f"DELETE FROM `{d}.product_embeddings` WHERE product_id = {NEW_ID}",
                f"DELETE FROM `{d}.stock` WHERE product_id = {NEW_ID}",
                f"DELETE FROM `{d}.products` WHERE product_id = {NEW_ID}"]
    raise HTTPException(404, "Unknown action")


@app.post("/api/data/{action}", dependencies=[Depends(guard)])
def data_action(action: str) -> dict:
    stmts = _sql(action)
    t0 = time.perf_counter()
    for s in stmts:
        yt._rows(s, [])
    shown = [s for s in stmts if not s.startswith("DELETE")] or stmts
    return {"action": action, "sql": shown, "ms": round((time.perf_counter() - t0) * 1000),
            "product": yt.check_stock(NEW_ID)}


@app.get("/api/data/product/{product_id}", dependencies=[Depends(guard)])
def data_product(product_id: int) -> dict:
    return yt.check_stock(product_id)


@app.get("/api/data/returns", dependencies=[Depends(guard)])
def data_returns() -> dict:
    rows = yt._rows(f"SELECT return_id, order_id, reason, created_at FROM `{DATASET}.returns` "
                    "ORDER BY created_at DESC LIMIT 5", [])
    return {"rows": yt._clean(rows)}

# ---------------------------------------------------------------- campaign media (Marketing moment)


class ImageIn(BaseModel):
    product_id: int = NEW_ID


class EditIn(BaseModel):
    turn: int = 1


def _png(b: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(b).decode()


@app.post("/api/media/image", dependencies=[Depends(guard)])
def media_image(body: ImageIn) -> dict:
    img, prompt, secs = media.hero_image(yt.check_stock(body.product_id))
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
