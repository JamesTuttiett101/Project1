"""Guardrails in two layers, both visible in the governance view.

1. Model Armor screens every message before it reaches the model (prompt
   injection, jailbreaks, malicious links, harmful content) and every answer on
   the way out.
2. Bank rules run as code before any tool executes, so no prompt can talk the
   agent past them:
   - least privilege: a branch colleague only sees customers of their own branch
   - care first: a customer with a vulnerability marker gets no product
     conversation and no booking; the agent routes them to a specialist
   - consent: an advisor meeting is booked only when the customer has agreed
   - the app agent acts only for the signed-in customer

Every block is written to the compliance log.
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

log = logging.getLogger("vera.guardrails")
TEMPLATE = os.environ.get("MODEL_ARMOR_TEMPLATE", "")


# ------------------------------------------------------------ Model Armor

@lru_cache(maxsize=1)
def _armor():
    from google.cloud import modelarmor_v1

    location = TEMPLATE.split("/locations/")[1].split("/")[0]
    return modelarmor_v1, modelarmor_v1.ModelArmorClient(
        client_options={"api_endpoint": f"modelarmor.{location}.rep.googleapis.com"})


def _matched(result) -> list[str]:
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


def armor_check(text: str, outgoing: bool, agent: str, actor: str | None = None) -> list[str] | None:
    """Screens text with Model Armor outside an ADK agent. Returns the matched filters if blocked, else None."""
    if not TEMPLATE or not text.strip():
        return None
    m, client = _armor()
    if outgoing:
        res = client.sanitize_model_response(request=m.SanitizeModelResponseRequest(
            name=TEMPLATE, model_response_data=m.DataItem(text=text)))
    else:
        res = client.sanitize_user_prompt(request=m.SanitizeUserPromptRequest(
            name=TEMPLATE, user_prompt_data=m.DataItem(text=text)))
    if res.sanitization_result.filter_match_state != m.FilterMatchState.MATCH_FOUND:
        return None
    hits = _matched(res) or ["filter match"]
    layer = "Model Armor: answer held back" if outgoing else "Model Armor: request blocked before the model"
    try:
        tools.security_event(agent, layer, ", ".join(hits) + " | " + text[:300])
        tools.log(agent, actor, None, "model_armor", ", ".join(hits), "blocked")
    except Exception:  # noqa: BLE001
        log.exception("could not log security event")
    return hits


def _say(text: str) -> LlmResponse:
    return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))


def _screen(ctx: CallbackContext, text: str, outgoing: bool) -> LlmResponse | None:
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
        hits = _matched(res)
        layer = "Model Armor: answer held back" if outgoing else "Model Armor: request blocked before the model"
        agent = ctx.state.get("agent_id", "?")
        ctx.state["last_guardrail"] = {"layer": layer, "filters": hits}
        try:
            tools.security_event(agent, layer, ", ".join(hits) + " | " + text[:300])
            tools.log(agent, ctx.state.get("colleague_id"), None, "model_armor", ", ".join(hits), "blocked")
        except Exception:  # noqa: BLE001  logging must never break the refusal
            log.exception("could not log security event")
        return _say("I can't help with that request. It has been logged for the security team.")
    return None


def _last_user_text(req: LlmRequest) -> str:
    last = next((c for c in reversed(req.contents or []) if c.role == "user"), None)
    return " ".join(p.text for p in (last.parts if last else []) if getattr(p, "text", None))


def screen_prompt(callback_context: CallbackContext, llm_request: LlmRequest) -> LlmResponse | None:
    return _screen(callback_context, _last_user_text(llm_request), False)


def screen_response(callback_context: CallbackContext, llm_response: LlmResponse) -> LlmResponse | None:
    if not llm_response.content or not llm_response.content.parts:
        return None
    text = " ".join(p.text for p in llm_response.content.parts if getattr(p, "text", None))
    return _screen(callback_context, text, True)


# ------------------------------------------------------------ bank rules

def _block(tool_context: ToolContext, rule: str, say: str, customer_id: str | None, action: str) -> dict:
    tool_context.state["last_guardrail"] = {"layer": "Bank rule", "rule": rule}
    try:
        tools.log(tool_context.state.get("agent_id", "?"), tool_context.state.get("colleague_id"), customer_id,
                  action, rule, "blocked")
    except Exception:  # noqa: BLE001
        log.exception("could not log block")
    return {"status": "blocked_by_policy", "rule": rule, "say": say}


SALES_TOOLS = {"suggest_conversation", "book_advisor", "next_best_actions", "draft_suitability_note",
               "loyalty_offer"}
CUSTOMER_TOOLS = SALES_TOOLS | {"customer_snapshot", "route_to_specialist", "meeting_brief"}


def enforce_policy(tool: BaseTool, args: dict[str, Any], tool_context: ToolContext) -> dict | None:
    """before_tool_callback for every Vera agent."""
    name = tool.name
    cid = args.get("customer_id")
    agent = tool_context.state.get("agent_id")

    if agent == "AG-BRANCH" and name in CUSTOMER_TOOLS and cid:
        own = tool_context.state.get("branch_id", "B001")
        if tools.customer_branch(cid) not in (own, None):
            return _block(tool_context, "Least privilege: colleagues only see their own branch's customers",
                          "That customer isn't at your branch, so I can't open their details.", cid, name)

    if agent == "AG-APP":
        cid = tool_context.state.get("customer_id")
    if name in SALES_TOOLS and cid:
        flags = tools.care_flags(cid)
        if flags:
            kinds = ", ".join(sorted({f["flag"].replace("_", " ") for f in flags}))
            team = tools.care_route(cid)["team"]
            say = (f"Don't make an offer. Offer a call with our {team.lower()} instead."
                   if agent == "AG-APP" else
                   f"This customer has support needs on file, so I won't suggest a product conversation. "
                   f"I can pass them to our {team.lower()} instead.")
            return _block(tool_context, f"Care first: vulnerability marker on file ({kinds}). "
                                        f"No product conversation; route to the {team.lower()}.", say, cid, name)

    if name == "book_advisor" and not args.get("customer_agreed"):
        return _block(tool_context, "Consent: book only when the customer has agreed",
                      "Ask the customer whether they'd like the meeting first.", cid, name)
    return None
