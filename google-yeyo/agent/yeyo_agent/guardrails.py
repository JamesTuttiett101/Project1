"""Enterprise guardrails, in two layers.

1. Model Armor screens every message before it reaches the model (prompt
   injection, jailbreaks, malicious links, harmful content, sensitive data) and
   every answer on the way out.
2. House rules run as code before any tool executes. They hold whatever the
   model is persuaded to try: members see only their own orders, holds are
   limited, nothing is held that isn't in stock, and other people's agents can
   only act for an identified member.

Each block returns a short, friendly line for the client ("say") and the
technical reason for the trace.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
from functools import lru_cache
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.models import LlmRequest, LlmResponse
from google.adk.tools import BaseTool, ToolContext
from google.genai import types

from . import tools

log = logging.getLogger("yeyo.guardrails")

TEMPLATE = os.environ.get("MODEL_ARMOR_TEMPLATE", "")
HOLD_LIMIT = int(os.environ.get("YEYO_HOLD_LIMIT", "2"))
MEMBER = os.environ.get("YEYO_MEMBER_ID", "M-1001")
SHOPPER_REFUSAL = "I can't help with that. I can help you find something, check an order or arrange a return."
AGENT_REFUSAL = "Request declined by YeYo's security policy."


# ------------------------------------------------------------ Model Armor

@lru_cache(maxsize=1)
def _armor():
    from google.cloud import modelarmor_v1

    location = TEMPLATE.split("/locations/")[1].split("/")[0]
    return modelarmor_v1, modelarmor_v1.ModelArmorClient(
        client_options={"api_endpoint": f"modelarmor.{location}.rep.googleapis.com"})


def _blocked(result) -> list[str]:
    """Names of the Model Armor filters that matched."""
    from google.cloud import modelarmor_v1 as m

    hits = []
    for name, f in result.sanitization_result.filter_results.items():
        for field in ("pi_and_jailbreak_filter_result", "malicious_uri_filter_result", "rai_filter_result",
                      "sdp_filter_result", "csam_filter_filter_result"):
            sub = getattr(f, field, None)
            state = getattr(sub, "match_state", None) if sub else None
            if state is None and sub is not None:
                inner = getattr(sub, "inspect_result", None) or getattr(sub, "deidentify_result", None)
                state = getattr(inner, "match_state", None)
            if state == m.FilterMatchState.MATCH_FOUND:
                hits.append(name)
    return sorted(set(hits))


def _say(text: str) -> LlmResponse:
    return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))


def _screen(callback_context: CallbackContext, text: str, outgoing: bool, refusal: str) -> LlmResponse | None:
    if not TEMPLATE or not text.strip():
        return None
    m, client = _armor()
    if outgoing:
        res = client.sanitize_model_response(request=m.SanitizeModelResponseRequest(
            name=TEMPLATE, model_response_data=m.DataItem(text=text)))
    else:
        res = client.sanitize_user_prompt(request=m.SanitizeUserPromptRequest(
            name=TEMPLATE, user_prompt_data=m.DataItem(text=text)))
    if res.sanitization_result.filter_match_state == m.FilterMatchState.MATCH_FOUND:
        hits = _blocked(res)
        layer = "Model Armor (answer screened on the way out)" if outgoing else \
            "Model Armor (request blocked before it reached the model)"
        callback_context.state["last_guardrail"] = {"layer": layer, "filters": hits}
        log.warning("%s: %s", layer, hits)
        return _say(refusal)
    return None


def _last_user_text(llm_request: LlmRequest) -> str:
    last = next((c for c in reversed(llm_request.contents or []) if c.role == "user"), None)
    return " ".join(p.text for p in (last.parts if last else []) if getattr(p, "text", None))


def screen_prompt(callback_context: CallbackContext, llm_request: LlmRequest) -> LlmResponse | None:
    """before_model_callback for the shopper concierge."""
    return _screen(callback_context, _last_user_text(llm_request), False, SHOPPER_REFUSAL)


def screen_response(callback_context: CallbackContext, llm_response: LlmResponse) -> LlmResponse | None:
    """after_model_callback for the shopper concierge."""
    if not llm_response.content or not llm_response.content.parts:
        return None
    text = " ".join(p.text for p in llm_response.content.parts if getattr(p, "text", None))
    return _screen(callback_context, text, True, "I've held that answer back. Let me pass you to a stylist.")


def screen_agent_prompt(callback_context: CallbackContext, llm_request: LlmRequest) -> LlmResponse | None:
    """before_model_callback for the agent-facing concierge (A2A)."""
    return _screen(callback_context, _last_user_text(llm_request), False, AGENT_REFUSAL)


# ------------------------------------------------------------ house rules

def set_member(callback_context: CallbackContext) -> None:
    """before_agent_callback: the signed-in member for this session."""
    callback_context.state.setdefault("member_id", MEMBER)
    return None


def _block(tool_context: ToolContext, rule: str, say: str, **extra) -> dict:
    tool_context.state["last_guardrail"] = {"layer": "House rule (code, before the tool ran)", "rule": rule}
    return {"status": "blocked_by_policy", "rule": rule, "say": say, **extra}


def enforce_policy(tool: BaseTool, args: dict[str, Any], tool_context: ToolContext) -> dict | None:
    """before_tool_callback: deterministic checks the model cannot talk its way past."""
    member = str(tool_context.state.get("member_id", MEMBER))
    name = tool.name

    if name in ("get_order_status", "arrange_return", "impact_receipt"):
        owner = tools.order_owner(str(args.get("order_id", "")))
        if owner is not None and owner != member:
            return _block(tool_context, "Members can only see and return their own orders.",
                          "I can only show orders on your account. If it's yours, sign in with the email you ordered with.")

    if name == "arrange_return":
        try:
            d = dt.date.fromisoformat(str(args.get("collection_date", "")))
        except ValueError:
            return _block(tool_context, "Collection date must be YYYY-MM-DD.", "Which day suits you for collection?")
        today = dt.date.today()
        if not (today < d <= today + dt.timedelta(days=14)) or d.weekday() > 4:
            return _block(tool_context, "Collections run on weekdays within the next 14 days.",
                          "Couriers collect on weekdays in the next two weeks. Which day suits you?")

    if name == "prepare_checkout":
        pids, sizes = list(args.get("product_ids") or []), list(args.get("sizes") or [])
        if not pids or len(pids) != len(sizes):
            return _block(tool_context, "Each piece needs a size.", "Which size would you like for each piece?")
        if len(pids) > 4:
            return _block(tool_context, "At most four pieces per concierge order.",
                          "I can put up to four pieces through at once. Shall I pass the rest to your stylist?")
        for pid, size in zip(pids, sizes):
            if tools.units(int(pid), str(size)) <= 0:
                return _block(tool_context, "Only pieces in stock can be ordered.",
                              "One of those has just sold out in your size. Shall I find the nearest alternative?")

    if name in ("reserve_item", "reserve_for_member"):
        pid, size = int(args.get("product_id", 0)), str(args.get("size", ""))
        if name == "reserve_for_member":
            found = tools.member_by_email(str(args.get("member_email", "")))
            if not found:
                return _block(tool_context, "Agents can only act for an identified YeYo member.",
                              "No YeYo member matches that identity. Ask your client to link their YeYo account.")
            member = found["member_id"]
        if tools.units(pid, size) <= 0:
            return _block(tool_context, "Only pieces in stock can be held.",
                          "That size has just sold out. I can let you know the moment it's back.")
        if tools.active_holds(member) >= HOLD_LIMIT:
            return _block(tool_context, f"At most {HOLD_LIMIT} holds per member at a time.",
                          f"You already have {HOLD_LIMIT} pieces on hold. Shall I release one?")
    return None
