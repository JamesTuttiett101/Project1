"""YeYo's front door for other people's agents: a simplified, UCP-style
commerce API.

Modelled on Google's Universal Commerce Protocol pattern (a discovery manifest
at /.well-known/ucp, then checkout sessions), with an AP2-style consent step:
no order is created until the member approves on their own device and the
agent presents the resulting signed mandate. The signature here is an HMAC,
standing in for AP2's cryptographic proof of consent. This is a working
demonstration of the pattern, not a certified UCP or AP2 implementation.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from yeyo_agent import tools as yt

router = APIRouter()
SECRET = (os.environ.get("MANDATE_SECRET") or os.environ.get("DEMO_PASSCODE", "dev")).encode()
VERSION = "2026-01-11"
SESSIONS: dict[str, dict[str, Any]] = {}


def _base(request: Request) -> str:
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    return f"{proto}://{request.headers.get('host', request.url.netloc)}"


@router.get("/.well-known/ucp")
def manifest(request: Request) -> dict:
    base = _base(request)
    return {
        "note": "Simplified, UCP-style manifest for the YeYo demo.",
        "ucp": {"version": VERSION},
        "merchant": {"name": "YeYo", "country": "GB", "currency": "GBP",
                     "policies": {"discounts": "none, ever", "returns": "30 days, collected free",
                                  "delivery": "complimentary next-day in the UK"}},
        "services": {"dev.ucp.shopping": {"version": VERSION, "rest": {"endpoint": f"{base}/ucp"}}},
        "capabilities": [
            {"name": "dev.ucp.shopping.checkout", "version": VERSION},
            {"name": "dev.ucp.shopping.fulfillment", "version": VERSION},
        ],
        "consent": {"required_above_gbp": 0, "style": "AP2-style signed mandate from the member's device"},
        "agents": {"a2a_agent_card": f"{base}/a2a/concierge/.well-known/agent-card.json"},
    }


class Line(BaseModel):
    product_id: int
    size: str
    quantity: int = 1


class CreateSession(BaseModel):
    line_items: list[Line]
    buyer: dict
    agent: dict = {}


def _sign(payload: dict) -> str:
    return hmac.new(SECRET, json.dumps(payload, sort_keys=True).encode(), hashlib.sha256).hexdigest()


@router.post("/ucp/checkout-sessions")
def create_session(body: CreateSession) -> dict:
    member = yt.member_by_email(str(body.buyer.get("email", "")))
    if not member:
        raise HTTPException(403, "Buyer is not an identified YeYo member. Link the YeYo account first.")
    lines, total = [], 0.0
    for li in body.line_items:
        d = yt.product_details(li.product_id)
        if d.get("status") != "ok":
            raise HTTPException(404, f"Unknown product {li.product_id}")
        if yt.units(li.product_id, li.size) < li.quantity:
            raise HTTPException(409, f"{d['product']['name']} in {li.size} is not in stock")
        price = float(d["product"]["price_gbp"])
        lines.append({"product_id": li.product_id, "name": d["product"]["name"], "colour": d["product"]["colour"],
                      "size": li.size, "quantity": li.quantity, "price_gbp": price})
        total += price * li.quantity
    sid = "cs_" + uuid.uuid4().hex[:12]
    SESSIONS[sid] = {
        "id": sid, "status": "requires_buyer_consent", "member_id": member["member_id"],
        "member_name": member["name"], "agent": body.agent.get("name", "personal agent"),
        "line_items": lines, "currency": "GBP",
        "totals": {"items_gbp": total, "delivery_gbp": 0.0, "total_gbp": total},
        "fulfillment": {"method": "Complimentary next-day delivery", "address": "Member's saved address"},
        "consent_request": {"to": "member's device", "message": f"Approve £{total:,.0f} at YeYo?"},
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
    return SESSIONS[sid]


@router.get("/ucp/checkout-sessions/{sid}")
def get_session(sid: str) -> dict:
    if sid not in SESSIONS:
        raise HTTPException(404, "No such checkout session")
    return SESSIONS[sid]


class Consent(BaseModel):
    approved: bool


@router.post("/ucp/checkout-sessions/{sid}/consent")
def consent(sid: str, body: Consent) -> dict:
    """Called from the member's own device, never by the agent."""
    s = SESSIONS.get(sid) or {}
    if not s:
        raise HTTPException(404, "No such checkout session")
    if not body.approved:
        s["status"] = "declined_by_buyer"
        return {"status": s["status"]}
    payload = {"session_id": sid, "member_id": s["member_id"], "total_gbp": s["totals"]["total_gbp"],
               "issued_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    s["status"] = "consent_granted"
    return {"status": s["status"], "mandate": {**payload, "signature": _sign(payload)}}


class Complete(BaseModel):
    mandate: dict


@router.post("/ucp/checkout-sessions/{sid}/complete")
def complete(sid: str, body: Complete) -> dict:
    s = SESSIONS.get(sid) or {}
    if not s:
        raise HTTPException(404, "No such checkout session")
    m = dict(body.mandate)
    sig = m.pop("signature", "")
    if not hmac.compare_digest(sig, _sign(m)) or m.get("session_id") != sid or \
            m.get("total_gbp") != s["totals"]["total_gbp"]:
        raise HTTPException(403, "Mandate is missing, altered or for a different basket")
    if s["status"] == "completed":
        return s
    oid = "YO-" + str(30000 + len([x for x in SESSIONS.values() if x.get("status") == "completed"]) +
                      int(uuid.uuid4().int % 900))
    ds = yt.DATASET
    P = yt.P
    yt._rows(f"""INSERT INTO `{ds}.orders` (order_id, member_id, status, channel, placed_at, shipped_at,
                 delivered_at, total_gbp) VALUES (@o, @m, 'Processing', @c, CURRENT_TIMESTAMP(), NULL, NULL, @t)""",
             [P("o", "STRING", oid), P("m", "STRING", s["member_id"]), P("c", "STRING", "agent: " + s["agent"]),
              P("t", "FLOAT64", s["totals"]["total_gbp"])])
    for li in s["line_items"]:
        yt._rows(f"""INSERT INTO `{ds}.order_items` (order_id, product_id, size, price_gbp)
                     VALUES (@o, @p, @s, @pr)""",
                 [P("o", "STRING", oid), P("p", "INT64", li["product_id"]), P("s", "STRING", li["size"]),
                  P("pr", "FLOAT64", li["price_gbp"])])
        yt._rows(f"""UPDATE `{ds}.stock` SET units = GREATEST(units - @q, 0), updated_at = CURRENT_TIMESTAMP()
                     WHERE product_id = @p AND size = @s""",
                 [P("q", "INT64", li["quantity"]), P("p", "INT64", li["product_id"]), P("s", "STRING", li["size"])])
    s.update(status="completed", order_id=oid, completed_at=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"))
    return s
