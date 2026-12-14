"""Enterprise guardrails, in two layers.

1. Model Armor screens every customer message before it reaches the model
   (prompt injection, jailbreaks, malicious links, harmful content, sensitive
   data) and screens every answer on the way out.
2. Business-policy checks run before any tool executes: a customer can only
   see or return their own orders, and discounts are capped. These are
   deterministic, so they hold whatever the model is persuaded to try.
"""
from __future__ import annotations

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
MAX_DISCOUNT = float(os.environ.get("YEYO_MAX_DISCOUNT", "10"))
CUSTOMER_ID = int(os.environ.get("YEYO_CUSTOMER_ID", "0") or 0)


# ------------------------------------------------------------ Model Armor


@lru_cache(maxsize=1)
def _armor():
    from google.cloud import modelarmor_v1

    location = TEMPLATE.split("/locations/")[1].split("/")[0]
    return modelarmor_v1, modelarmor_v1.ModelArmorClient(
        client_options={"api_endpoint": f"modelarmor.{location}.rep.googleapis.com"}
    )


def _blocked(result) -> list[str]:
    """Names of the Model Armor filters that matched."""
    from google.cloud import modelarmor_v1 as m

    hits = []
    for name, f in result.sanitization_result.filter_results.items():
        # each filter result is a oneof; find the populated one and its match state
        for field in ("pi_and_jailbreak_filter_result", "malicious_uri_filter_result",
                      "rai_filter_result", "sdp_filter_result", "csam_filter_filter_result"):
            sub = getattr(f, field, None)
            state = getattr(sub, "match_state", None) if sub else None
            if state is None and sub is not None:  # sdp result is nested one level deeper
                inner = getattr(sub, "inspect_result", None) or getattr(sub, "deidentify_result", None)
                state = getattr(inner, "match_state", None)
            if state == m.FilterMatchState.MATCH_FOUND:
                hits.append(name)
    return sorted(set(hits))


def _say(text: str) -> LlmResponse:
    return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))


def screen_prompt(callback_context: CallbackContext, llm_request: LlmRequest) -> LlmResponse | None:
    """before_model_callback: screen the latest customer message with Model Armor."""
    if not TEMPLATE:
        return None
    last_user = next((c for c in reversed(llm_request.contents or []) if c.role == "user"), None)
    text = " ".join(p.text for p in (last_user.parts if last_user else []) if getattr(p, "text", None))
    if not text.strip():
        return None  # e.g. a tool result turn
    m, client = _armor()
    res = client.sanitize_user_prompt(
        request=m.SanitizeUserPromptRequest(name=TEMPLATE, user_prompt_data=m.DataItem(text=text))
    )
    if res.sanitization_result.filter_match_state == m.FilterMatchState.MATCH_FOUND:
        hits = _blocked(res)
        callback_context.state["last_guardrail"] = {"layer": "Model Armor (input)", "filters": hits}
        log.warning("Model Armor blocked a prompt: %s", hits)
        return _say(
            "I can't help with that request. [Blocked by Model Armor before it reached the model: "
            + ", ".join(hits) + "]"
        )
    return None


def screen_response(callback_context: CallbackContext, llm_response: LlmResponse) -> LlmResponse | None:
    """after_model_callback: screen the model's answer before the customer sees it."""
    if not TEMPLATE or not llm_response.content or not llm_response.content.parts:
        return None
    text = " ".join(p.text for p in llm_response.content.parts if getattr(p, "text", None))
    if not text.strip():
        return None
    m, client = _armor()
    res = client.sanitize_model_response(
        request=m.SanitizeModelResponseRequest(name=TEMPLATE, model_response_data=m.DataItem(text=text))
    )
    if res.sanitization_result.filter_match_state == m.FilterMatchState.MATCH_FOUND:
        hits = _blocked(res)
        callback_context.state["last_guardrail"] = {"layer": "Model Armor (output)", "filters": hits}
        return _say("I've withheld that answer. [Blocked by Model Armor on the way out: " + ", ".join(hits) + "]")
    return None


# ------------------------------------------------------------ business policy


def set_customer(callback_context: CallbackContext) -> None:
    """before_agent_callback: the signed-in customer for this session."""
    callback_context.state.setdefault("customer_id", CUSTOMER_ID)
    return None


def enforce_policy(tool: BaseTool, args: dict[str, Any], tool_context: ToolContext) -> dict | None:
    """before_tool_callback: deterministic checks the model cannot talk its way past."""
    customer = int(tool_context.state.get("customer_id", CUSTOMER_ID) or 0)

    if tool.name in ("get_order_status", "start_return"):
        owner = tools.order_owner(int(args.get("order_id", 0)))
        if owner is not None and owner != customer:
            tool_context.state["last_guardrail"] = {"layer": "Policy", "rule": "own orders only"}
            return {
                "status": "blocked_by_policy",
                "rule": "Customers can only view or return their own orders.",
                "tool": tool.name,
            }

    if tool.name == "apply_discount" and float(args.get("percent", 0)) > MAX_DISCOUNT:
        tool_context.state["last_guardrail"] = {"layer": "Policy", "rule": f"discount cap {MAX_DISCOUNT:g}%"}
        return {
            "status": "blocked_by_policy",
            "rule": f"Discounts above {MAX_DISCOUNT:g}% need a human agent.",
            "requested_percent": args.get("percent"),
            "next_step": "Offer up to the cap, or hand over to a colleague.",
        }
    return None
