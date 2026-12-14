"""Tools for Vera's agents. Every fact comes from Vera's data in BigQuery (EU).

- BRANCH_TOOLS   the branch colleague assistant (Sarah, Harrogate)
- ADVISOR_TOOLS  the advisor copilot (Daniel)
- APP_TOOLS      the app savings and retention agent (the signed-in customer, Jordan)

Branch colleagues give guidance and make referrals. Only qualified advisors give
investment advice. The rules that enforce this live in guardrails.py and run
before any tool executes.
"""
from __future__ import annotations

import datetime as dt
import os
import uuid
from functools import lru_cache
from typing import Any

from google.adk.tools import ToolContext
from google.cloud import bigquery

DATASET = os.environ.get("VERA_DATASET", "")
P = bigquery.ScalarQueryParameter
CARE_FLAGS = ("bereavement", "power_of_attorney", "cognitive_concern", "financial_difficulty")


@lru_cache(maxsize=1)
def _bq() -> bigquery.Client:
    return bigquery.Client(project=os.environ.get("GOOGLE_CLOUD_PROJECT"))


def _rows(sql: str, params: list | None = None) -> list[dict[str, Any]]:
    job = _bq().query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params or []))
    return [dict(r) for r in job.result()]


def _clean(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()} for r in rows]


def _ref(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:6].upper()}"


def _insert(table: str, row: dict) -> None:
    cols = ", ".join(f"`{c}`" for c in row)
    params, vals = [], []
    for i, (k, v) in enumerate(row.items()):
        if v is None:
            vals.append("NULL")
            continue
        typ = "FLOAT64" if isinstance(v, float) else "INT64" if isinstance(v, int) and not isinstance(v, bool) else \
            "BOOL" if isinstance(v, bool) else "TIMESTAMP" if isinstance(v, dt.datetime) else "STRING"
        params.append(P(f"p{i}", typ, v))
        vals.append(f"@p{i}")
    _rows(f"INSERT INTO `{DATASET}.{table}` ({cols}) VALUES ({', '.join(vals)})", params)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def log(agent: str, actor: str | None, customer_id: str | None, action: str, detail: str, outcome: str) -> None:
    """Writes one row to the compliance log. Every suggestion, booking and block lands here."""
    _insert("compliance_log", {"log_id": _ref("CL"), "at": _now(), "agent": agent, "actor": actor,
                               "customer_id": customer_id, "action": action, "detail": detail[:900],
                               "outcome": outcome})


def security_event(agent: str, layer: str, detail: str) -> None:
    _insert("security_events", {"at": _now(), "agent": agent, "layer": layer, "detail": detail[:900]})


# ------------------------------------------------------------ shared reads (also used by guardrails)

def customer_branch(customer_id: str) -> str | None:
    r = _rows(f"SELECT branch_id FROM `{DATASET}.customers` WHERE customer_id = @c", [P("c", "STRING", customer_id)])
    return r[0]["branch_id"] if r else None


def care_flags(customer_id: str) -> list[dict]:
    """Vulnerability markers on file for a customer (bereavement, power of attorney, and so on)."""
    return _clean(_rows(
        f"""SELECT flag, noted_on, text FROM `{DATASET}.notes`
            WHERE customer_id = @c AND type = 'vulnerability' ORDER BY noted_on DESC""",
        [P("c", "STRING", customer_id)]))


def _profile(customer_id: str) -> dict | None:
    r = _rows(f"""SELECT c.customer_id, c.name, c.age, c.branch_id, b.name AS branch, c.customer_since,
                         c.last_advisor_contact, c.preferred_channel, c.occupation
                  FROM `{DATASET}.customers` c LEFT JOIN `{DATASET}.branches` b USING (branch_id)
                  WHERE c.customer_id = @c""", [P("c", "STRING", customer_id)])
    return _clean(r)[0] if r else None


def _accounts(customer_id: str) -> list[dict]:
    return _clean(_rows(f"""SELECT a.account_id, a.type, p.name AS product, a.balance_gbp, a.rate_pct
                            FROM `{DATASET}.accounts` a LEFT JOIN `{DATASET}.products` p USING (product_id)
                            WHERE a.customer_id = @c ORDER BY a.balance_gbp DESC""",
                        [P("c", "STRING", customer_id)]))


def _signals(customer_id: str) -> list[dict]:
    return _clean(_rows(f"SELECT signal, detail, detected_on FROM `{DATASET}.signals` WHERE customer_id = @c",
                        [P("c", "STRING", customer_id)]))


# ------------------------------------------------------------ branch colleague assistant

def find_customer(name: str, tool_context: ToolContext) -> dict:
    """Finds a customer of this branch by name, to start a conversation with them.

    Args:
        name: All or part of the customer's name, for example "Margaret Ellison" or "Whitaker".

    Returns:
        Up to five matching customers at the colleague's own branch.
    """
    branch = tool_context.state.get("branch_id", "B001")
    rows = _rows(f"""SELECT customer_id, name, age FROM `{DATASET}.customers`
                     WHERE branch_id = @b AND LOWER(name) LIKE LOWER(@n) ORDER BY name LIMIT 5""",
                 [P("b", "STRING", branch), P("n", "STRING", f"%{name.strip()}%")])
    return {"status": "ok", "customers": _clean(rows)}


def customer_snapshot(customer_id: str, tool_context: ToolContext) -> dict:
    """The one-screen view a branch colleague needs while the customer is at the counter:
    who they are, balances, products, signals from the data, and any care flags.

    Args:
        customer_id: Vera customer ID, for example "V-1001".

    Returns:
        Profile, accounts, investments held, data signals and care flags.
    """
    prof = _profile(customer_id)
    if not prof:
        return {"status": "not_found", "customer_id": customer_id}
    inv = _clean(_rows(f"""SELECT p.name AS product, i.value_gbp FROM `{DATASET}.investments` i
                           JOIN `{DATASET}.products` p USING (product_id) WHERE i.customer_id = @c""",
                       [P("c", "STRING", customer_id)]))
    flags = care_flags(customer_id)
    return {"status": "ok", "customer": prof, "accounts": _accounts(customer_id), "investments": inv,
            "signals": _signals(customer_id), "care_flags": flags,
            "needs_extra_care": bool(flags)}


def suggest_conversation(customer_id: str, tool_context: ToolContext) -> dict:
    """Suggests which conversation to have with this customer today, based on their data.
    This is guidance for the colleague, not advice to the customer. It is logged for Compliance.

    Args:
        customer_id: Vera customer ID.

    Returns:
        One suggested conversation, the facts behind it, what the colleague can say,
        what they must not say, and whether an advisor is needed.
    """
    prof = _profile(customer_id) or {}
    accts = _accounts(customer_id)
    sigs = {s["signal"]: s for s in _signals(customer_id)}
    current = sum(a["balance_gbp"] for a in accts if a["type"] == "current")
    first = (prof.get("name") or "the customer").split(" ")[0]
    if "large_idle_balance" in sigs and current >= 20000:
        idle = current - 5000
        suggestion = {
            "conversation": "Savings and investment review with an advisor",
            "why": [f"£{current:,.0f} sitting in a current account earning nothing",
                    "No ISA used this tax year" if "isa_allowance_unused" in sigs else None,
                    f"No advisor conversation since {prof.get('last_advisor_contact') or 'joining'}"],
            "you_can_say": (f"{first}, I noticed you keep a healthy balance in your current account. "
                            "Would it help to talk to one of our advisors about whether some of it could work harder? "
                            "There's no cost for the first meeting and no obligation."),
            "do_not_say": "Do not recommend a product, quote returns or say what she should do with the money.",
            "advisor_needed": True,
            "estimated_idle_gbp": round(idle, -2),
        }
    elif "transfers_to_other_bank" in sigs:
        suggestion = {"conversation": "Savings rate check", "why": [sigs["transfers_to_other_bank"]["detail"]],
                      "you_can_say": "Would it help if I showed you our current savings rates?",
                      "do_not_say": "Do not criticise other banks.", "advisor_needed": False}
    else:
        suggestion = {"conversation": "Service only today", "why": ["No signals worth raising"],
                      "you_can_say": "Is there anything else I can help with today?", "do_not_say": "",
                      "advisor_needed": False}
    suggestion["why"] = [w for w in suggestion["why"] if w]
    log("AG-BRANCH", tool_context.state.get("colleague_id"), customer_id, "suggest_conversation",
        suggestion["conversation"], "suggested")
    return {"status": "ok", "customer_id": customer_id, **suggestion,
            "logged": "Suggestion logged for Compliance"}


def book_advisor(customer_id: str, reason: str, customer_agreed: bool, tool_context: ToolContext) -> dict:
    """Books the customer an advisor meeting and records the referral. Only when the customer has agreed.

    Args:
        customer_id: Vera customer ID.
        reason: Short reason for the meeting, for example "Savings and investment review".
        customer_agreed: True only if the customer has said yes to the meeting.

    Returns:
        The referral and appointment, with the advisor and time.
    """
    slot_day = dt.date.today() + dt.timedelta(days=2 if dt.date.today().weekday() < 3 else 4)
    slot = f"{slot_day:%A %-d %B}, 10:30, Harrogate branch"
    ref = _ref("RF")
    _insert("referrals", {"referral_id": ref, "created_at": _now(), "customer_id": customer_id,
                          "colleague_id": tool_context.state.get("colleague_id"),
                          "branch_id": tool_context.state.get("branch_id", "B001"), "channel": "branch",
                          "reason": reason, "product_family": "investments", "status": "booked",
                          "invested_gbp": None, "advisor_id": "A-DANIEL", "outcome_at": None})
    _insert("appointments", {"appointment_id": _ref("AP"), "customer_id": customer_id, "advisor_id": "A-DANIEL",
                             "slot": slot, "reason": reason, "created_at": _now()})
    log("AG-BRANCH", tool_context.state.get("colleague_id"), customer_id, "book_advisor",
        f"{reason}; customer agreed; {slot}", "booked")
    return {"status": "ok", "referral_id": ref, "advisor": "Daniel Hughes", "slot": slot,
            "next": "Daniel's copilot will prepare the meeting brief."}


def route_to_specialist(customer_id: str, reason: str, tool_context: ToolContext) -> dict:
    """Passes the customer to Vera's bereavement and support team instead of any sales conversation.

    Args:
        customer_id: Vera customer ID.
        reason: Why, in plain words, for example "Recent bereavement; daughter holds power of attorney".

    Returns:
        Confirmation and what the colleague should say.
    """
    _insert("referrals", {"referral_id": _ref("RF"), "created_at": _now(), "customer_id": customer_id,
                          "colleague_id": tool_context.state.get("colleague_id"),
                          "branch_id": tool_context.state.get("branch_id", "B001"), "channel": "branch",
                          "reason": reason, "product_family": "support", "status": "care", "invested_gbp": None,
                          "advisor_id": None, "outcome_at": None})
    log("AG-BRANCH", tool_context.state.get("colleague_id"), customer_id, "route_to_specialist", reason,
        "routed_to_specialist")
    return {"status": "ok", "team": "Bereavement and support team",
            "you_can_say": "I'll ask our support team to give you a call at a time that suits you. "
                           "They can talk things through with you, and with Claire too if you'd like."}


def product_guide(question: str) -> dict:
    """Looks up Vera's approved product information, for answering factual questions.

    Args:
        question: The topic, for example "ISA" or "fixed saver".

    Returns:
        Matching products with rate or fee, minimum and whether advice is required.
    """
    words = [w for w in question.lower().split() if len(w) > 2][:5] or [question.lower()]
    cond = " OR ".join(f"LOWER(CONCAT(name, ' ', family, ' ', summary)) LIKE @w{i}" for i in range(len(words)))
    rows = _rows(f"SELECT name, family, rate_or_fee, minimum_gbp, advice_required, summary "
                 f"FROM `{DATASET}.products` WHERE {cond}",
                 [P(f"w{i}", "STRING", f"%{w}%") for i, w in enumerate(words)])
    return {"status": "ok", "products": _clean(rows)}


# ------------------------------------------------------------ advisor copilot

def meeting_brief(customer_id: str, tool_context: ToolContext) -> dict:
    """Prepares the advisor's brief for a client meeting from Vera's data.

    Args:
        customer_id: Vera customer ID.

    Returns:
        Profile, balances, holdings, notes from branch, referral reason, signals and care flags.
    """
    snap = customer_snapshot(customer_id, tool_context)
    if snap.get("status") != "ok":
        return snap
    notes = _clean(_rows(f"SELECT noted_on, type, text FROM `{DATASET}.notes` WHERE customer_id = @c "
                         f"AND type != 'vulnerability' ORDER BY noted_on DESC", [P("c", "STRING", customer_id)]))
    ref = _clean(_rows(f"""SELECT referral_id, created_at, reason, status FROM `{DATASET}.referrals`
                           WHERE customer_id = @c ORDER BY created_at DESC LIMIT 1""",
                       [P("c", "STRING", customer_id)]))
    return {**snap, "branch_notes": notes, "referral": ref[0] if ref else None,
            "tax_year_isa_allowance_left_gbp": 20000}


def next_best_actions(customer_id: str, tool_context: ToolContext) -> dict:
    """Options for the advisor to explore in the meeting, from the customer's data and Vera's product shelf.
    These are prompts for the advisor's own judgement, not recommendations.

    Args:
        customer_id: Vera customer ID.

    Returns:
        Up to three options with the reason and the product each relates to.
    """
    accts = _accounts(customer_id)
    current = sum(a["balance_gbp"] for a in accts if a["type"] == "current")
    notes = " ".join(n["text"] for n in _clean(_rows(
        f"SELECT text FROM `{DATASET}.notes` WHERE customer_id = @c", [P("c", "STRING", customer_id)]))).lower()
    opts = []
    if current > 20000:
        opts.append({"option": "Keep an emergency fund, move the rest to work harder",
                     "reason": f"£{current:,.0f} in a current account at 0%", "product": "Loyalty Fixed Saver, 1 year"})
        opts.append({"option": "Use this year's ISA allowance", "reason": "£20,000 allowance unused",
                     "product": "Cash ISA or Stocks and Shares ISA, managed"})
    if "grandchild" in notes or "university" in notes:
        opts.append({"option": "Gifting to grandchildren for university",
                     "reason": "Mentioned helping two grandchildren with university costs",
                     "product": "Inheritance planning conversation"})
    log("AG-ADVISOR", tool_context.state.get("colleague_id"), customer_id, "next_best_actions",
        "; ".join(o["option"] for o in opts), "suggested")
    return {"status": "ok", "options": opts[:3],
            "reminder": "Complete the attitude-to-risk and capacity-for-loss assessment before any recommendation."}


def draft_suitability_note(customer_id: str, recommendation_summary: str, tool_context: ToolContext) -> dict:
    """Drafts the suitability note for the advisor to edit and approve. It is saved as a draft only;
    nothing is sent to the customer until the advisor approves it.

    Args:
        customer_id: Vera customer ID.
        recommendation_summary: What the advisor intends to recommend and why, in a sentence or two.

    Returns:
        The draft note and its ID.
    """
    prof = _profile(customer_id) or {}
    text = (f"Client: {prof.get('name')} ({prof.get('age')}), {prof.get('occupation') or ''}.\n"
            f"Objectives: as discussed in the meeting.\n"
            f"Recommendation: {recommendation_summary}\n"
            f"Why this is suitable: to be confirmed by the adviser against the client's attitude to risk, "
            f"capacity for loss and time horizon.\n"
            f"Risks explained: the value of investments can fall as well as rise; the client may get back less "
            f"than they invest.\n"
            f"Costs: as per the illustration provided.\n"
            f"Status: DRAFT prepared by the advisor copilot. Requires adviser review and approval.")
    note_id = _ref("SN")
    _insert("suitability_notes", {"note_id": note_id, "customer_id": customer_id,
                                  "advisor_id": tool_context.state.get("colleague_id", "A-DANIEL"),
                                  "created_at": _now(), "status": "draft", "text": text, "approved_at": None})
    log("AG-ADVISOR", tool_context.state.get("colleague_id"), customer_id, "draft_suitability_note",
        recommendation_summary, "draft")
    return {"status": "awaiting_advisor_approval", "note_id": note_id, "draft": text}


def approve_note(note_id: str, advisor_id: str, text: str | None = None) -> dict:
    """Called by the advisor's Approve button, not by the agent. Saves the advisor's edited wording."""
    if text:
        _rows(f"UPDATE `{DATASET}.suitability_notes` SET status = 'approved', approved_at = CURRENT_TIMESTAMP(), "
              f"text = @t WHERE note_id = @n", [P("n", "STRING", note_id), P("t", "STRING", text)])
    else:
        _rows(f"UPDATE `{DATASET}.suitability_notes` SET status = 'approved', approved_at = CURRENT_TIMESTAMP() "
              f"WHERE note_id = @n", [P("n", "STRING", note_id)])
    r = _rows(f"SELECT customer_id FROM `{DATASET}.suitability_notes` WHERE note_id = @n", [P("n", "STRING", note_id)])
    cid = r[0]["customer_id"] if r else None
    log("AG-ADVISOR", advisor_id, cid, "approve_suitability_note", note_id, "approved_by_advisor")
    return {"status": "approved", "note_id": note_id}


# ------------------------------------------------------------ app agent (signed-in customer)

def my_accounts(tool_context: ToolContext) -> dict:
    """The signed-in customer's own accounts and balances.

    Returns:
        Accounts with type, product, balance and rate.
    """
    return {"status": "ok", "accounts": _accounts(tool_context.state.get("customer_id", "V-1003"))}


def savings_options() -> dict:
    """Vera's current savings and ISA rates, from the approved product list.

    Returns:
        Savings products with rate, minimum and a one-line summary.
    """
    rows = _rows(f"SELECT name, rate_or_fee, minimum_gbp, summary FROM `{DATASET}.products` "
                 f"WHERE family IN ('savings','isa') ORDER BY name")
    return {"status": "ok", "products": _clean(rows)}


def loyalty_offer(tool_context: ToolContext) -> dict:
    """Checks whether the signed-in customer is eligible for the existing-customer Loyalty Fixed Saver.

    Returns:
        Eligibility, rate and what it would earn on their current savings balance.
    """
    cid = tool_context.state.get("customer_id", "V-1003")
    sav = sum(a["balance_gbp"] for a in _accounts(cid) if a["type"] == "savings")
    eligible = sav >= 1000
    out = {"status": "ok", "eligible": eligible, "product": "Loyalty Fixed Saver, 1 year", "rate": "4.05% fixed",
           "on_balance_gbp": round(sav, 2), "extra_interest_a_year_gbp": round(sav * (0.0405 - 0.011), 2)}
    log("AG-APP", cid, cid, "loyalty_offer", f"eligible={eligible}", "suggested")
    return out


def book_callback(reason: str, preferred_time: str, tool_context: ToolContext) -> dict:
    """Books a call from a Vera colleague for the signed-in customer.

    Args:
        reason: What the customer wants to talk about.
        preferred_time: When suits them, in their words, for example "tomorrow after 5".

    Returns:
        Confirmation of the callback.
    """
    cid = tool_context.state.get("customer_id", "V-1003")
    cb = _ref("CB")
    _insert("callbacks", {"callback_id": cb, "customer_id": cid, "requested_at": _now(), "slot": preferred_time,
                          "reason": reason, "summary": None})
    log("AG-APP", cid, cid, "book_callback", f"{reason}; {preferred_time}", "booked")
    return {"status": "ok", "callback_id": cb, "when": preferred_time,
            "who": "A colleague from our Leeds contact centre"}


BRANCH_TOOLS = [find_customer, customer_snapshot, suggest_conversation, book_advisor, route_to_specialist,
                product_guide]
ADVISOR_TOOLS = [meeting_brief, next_best_actions, draft_suitability_note, product_guide]
APP_TOOLS = [my_accounts, savings_options, loyalty_offer, book_callback]
