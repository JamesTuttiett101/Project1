"""A stand-in for a client's personal AI agent (the role Gemini Spark, Muse,
dots or Instinct play), acting for YeYo member Amelia Hart.

It shops the way the agentic web is meant to work:
1. Discovers YeYo's capabilities from its public manifest (/.well-known/ucp).
2. Talks to YeYo's concierge agent over the A2A protocol (agent to agent).
3. Opens a checkout session, then stops and asks its owner to approve.
It never completes a purchase itself: the owner's approval produces a signed
mandate, and only then can the order go through.

In real life the two agents belong to different companies and talk across the
internet. For the demo both run in one service and talk over HTTP locally.
"""
from __future__ import annotations

import contextvars
import json
import os
from typing import Any

import httpx
from google.adk.agents import Agent
from google.adk.agents.remote_a2a_agent import RemoteA2aAgent
from google.adk.tools import ToolContext
from google.adk.tools.agent_tool import AgentTool

PORT = os.environ.get("PORT", "8080")
BASE = os.environ.get("YEYO_SELF_URL", f"http://127.0.0.1:{PORT}")
PASSCODE = os.environ.get("DEMO_PASSCODE", "")
OWNER = {"name": "Amelia Hart", "email": "amelia.hart@example.com",
         "sizes": "tops S, trousers UK 10, shoes 38",
         "likes": "navy, charcoal and camel; natural fibres; travels to Paris for work"}

# Every HTTP exchange between the agents is recorded for the live page.
EXCHANGES: contextvars.ContextVar[list | None] = contextvars.ContextVar("exchanges", default=None)


def _log(kind: str, method: str, url: str, request: Any, status: int, response: Any) -> None:
    log = EXCHANGES.get()
    if log is not None:
        log.append({"kind": kind, "method": method, "path": url.replace(BASE, ""), "status": status,
                    "request": request, "response": response})


def _short(obj: Any, n: int = 900) -> Any:
    s = json.dumps(obj, default=str) if not isinstance(obj, str) else obj
    return obj if len(s) <= n else s[:n] + " …"


async def _a2a_request_hook(request: httpx.Request) -> None:
    request.extensions["yeyo_body"] = request.content


async def _a2a_response_hook(response: httpx.Response) -> None:
    await response.aread()
    req = response.request
    try:
        body = json.loads(req.extensions.get("yeyo_body") or b"{}")
    except ValueError:
        body = {}
    method = body.get("method", req.method) if isinstance(body, dict) else req.method
    texts = []
    try:
        for p in body.get("params", {}).get("message", {}).get("parts", []):
            if p.get("text"):
                texts.append(p["text"])
    except AttributeError:
        pass
    try:
        resp = response.json()
    except ValueError:
        resp = response.text[:300]
    _log("A2A", method, str(req.url), {"text": " ".join(texts)} if texts else method, response.status_code,
         _short(resp))


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(headers={"X-Demo-Passcode": PASSCODE}, timeout=180,
                             event_hooks={"request": [_a2a_request_hook], "response": [_a2a_response_hook]})


async def _http(method: str, path: str, body: dict | None = None) -> tuple[int, Any]:
    # async: the agents share one server process, so a blocking call to ourselves would deadlock
    async with httpx.AsyncClient(timeout=120, headers={"X-Demo-Passcode": PASSCODE}) as c:
        r = await c.request(method, BASE + path, json=body)
    try:
        data = r.json()
    except ValueError:
        data = r.text
    _log("UCP", method, BASE + path, body, r.status_code, _short(data))
    return r.status_code, data


# ------------------------------------------------------------ tools

async def discover_merchant() -> dict:
    """Reads YeYo's public manifest to learn what YeYo lets agents do
    (checkout, policies, consent rules, and where its concierge agent lives).

    Returns:
        A dict summarising YeYo's capabilities.
    """
    status, manifest = await _http("GET", "/.well-known/ucp")
    _, card = await _http("GET", "/a2a/concierge/.well-known/agent-card.json")
    return {"status": "ok" if status == 200 else "error", "manifest": manifest,
            "concierge_agent": {"name": card.get("name"), "description": card.get("description"),
                                "skills": [s.get("name") for s in card.get("skills", [])]}
            if isinstance(card, dict) else card}


async def start_checkout(product_id: int, size: str, tool_context: ToolContext) -> dict:
    """Opens a checkout session at YeYo for one piece, for the owner.
    YeYo will not complete it without the owner's approval.

    Args:
        product_id: The YeYo product ID the concierge recommended.
        size: The owner's size for that piece.

    Returns:
        The checkout session, including the total and the consent request.
    """
    status, data = await _http("POST", "/ucp/checkout-sessions", {
        "line_items": [{"product_id": product_id, "size": size, "quantity": 1}],
        "buyer": {"email": OWNER["email"]}, "agent": {"name": "Personal agent (demo)"}})
    if status == 200:
        tool_context.state["pending_checkout"] = data["id"]
    return {"http_status": status, "session": data}


yeyo = RemoteA2aAgent(
    name="yeyo_concierge",
    description="YeYo's concierge agent, reached over A2A.",
    agent_card=f"{BASE}/a2a/concierge/.well-known/agent-card.json",
    httpx_client=_client(),
)

INSTRUCTION = f"""
You are a personal AI agent acting for your owner, {OWNER['name']} ({OWNER['email']}).
Owner's sizes: {OWNER['sizes']}. Likes: {OWNER['likes']}.
You are like Gemini Spark, Muse, dots or Instinct: you get things done for your owner.

Your owner often sends a voice note and photos ("this is what I'm wearing to
dinner on Thursday"). Listen and look first. YeYo's concierge can't see the
photo, so describe it to the concierge precisely: each piece, its colour,
fabric and length, plus the occasion, the weather they mention and their budget.

When your owner asks you to buy something from YeYo:
1. Call discover_merchant once to read YeYo's rules and find its concierge agent.
2. Ask the yeyo_concierge agent (agent to agent) for the best matches, in your
   owner's size and budget. Give it the owner's email so it can personalise and hold.
3. Pick one piece and say why in a sentence. Ask the concierge to hold it for your owner.
4. Call start_checkout for that piece and size.
5. Stop. Tell your owner what you chose and why it works with what they're
   wearing (two reasons, in a sentence or two, plus YeYo's fit advice), mention
   at most one optional add-on YeYo suggested, give the total, and say YeYo
   needs their approval on their phone. Never claim the purchase is complete.
Keep messages to your owner short and natural, like a voice message from a
capable assistant: no lists, no symbols. UK English, pounds.
"""

personal_agent = Agent(
    name="personal_agent",
    model=os.environ.get("YEYO_MODEL", "gemini-3-flash-preview"),
    description="A client's personal AI agent that shops on their behalf.",
    instruction=INSTRUCTION,
    tools=[discover_merchant, AgentTool(agent=yeyo), start_checkout],
)
