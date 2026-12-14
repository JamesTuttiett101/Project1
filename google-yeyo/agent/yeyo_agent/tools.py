"""Tools for YeYo's concierge. Every fact comes from YeYo's data in BigQuery.

Two sets:
- SHOPPER_TOOLS for the signed-in member on yeyo's website (orders, returns,
  holds, appointments, repairs, a human stylist).
- AGENT_TOOLS for other people's agents calling over A2A (catalogue, availability
  and holds for an identified member only; no orders, no personal data).
"""
from __future__ import annotations

import datetime as dt
import os
import uuid
from functools import lru_cache
from typing import Any

from google.adk.tools import ToolContext
from google.cloud import bigquery

DATASET = os.environ.get("YEYO_DATASET", "")
DEFAULT_MEMBER = os.environ.get("YEYO_MEMBER_ID", "M-1001")
P = bigquery.ScalarQueryParameter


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


def _member(tool_context: ToolContext | None) -> str:
    if tool_context is not None:
        return str(tool_context.state.get("member_id", DEFAULT_MEMBER))
    return DEFAULT_MEMBER


# ------------------------------------------------------------ used by guardrails

def order_owner(order_id: str) -> str | None:
    r = _rows(f"SELECT member_id FROM `{DATASET}.orders` WHERE order_id = @o", [P("o", "STRING", order_id)])
    return r[0]["member_id"] if r else None


def active_holds(member_id: str) -> int:
    r = _rows(f"SELECT COUNT(*) AS n FROM `{DATASET}.holds` WHERE member_id = @m AND expires_at > CURRENT_TIMESTAMP()",
              [P("m", "STRING", member_id)])
    return int(r[0]["n"]) if r else 0


def member_by_email(email: str) -> dict | None:
    r = _rows(f"SELECT member_id, name, tier FROM `{DATASET}.members` WHERE LOWER(email) = LOWER(@e)",
              [P("e", "STRING", email)])
    return r[0] if r else None


def units(product_id: int, size: str) -> int:
    r = _rows(f"SELECT units FROM `{DATASET}.stock` WHERE product_id = @p AND size = @s",
              [P("p", "INT64", product_id), P("s", "STRING", size)])
    return int(r[0]["units"]) if r else 0


# ------------------------------------------------------------ catalogue (shared)

def search_products(query: str, max_results: int = 5, line: str = "", max_price_gbp: float = 0) -> dict:
    """Finds YeYo pieces that match what the client is looking for.

    Runs a semantic (vector) search over YeYo's catalogue in BigQuery, then
    applies any filters, and returns price and the sizes currently in stock.

    Args:
        query: What the client wants, in their own words.
        max_results: How many pieces to return, 1 to 8.
        line: Optional filter: "Women", "Men" or "Unisex". Leave empty for all.
        max_price_gbp: Optional price ceiling in pounds. 0 means no limit.

    Returns:
        A dict with matching pieces, best match first.
    """
    k = max(1, min(int(max_results), 8))
    sql = f"""
    WITH stocked AS (SELECT product_id, ARRAY_AGG(STRUCT(size, units) ORDER BY size) AS in_stock
                  FROM `{DATASET}.stock` WHERE units > 0 GROUP BY product_id)
    SELECT base.product_id, p.name, p.line, p.category, p.colour, p.price_gbp, p.made_in, p.new_in,
           IFNULL(st.in_stock, []) AS in_stock,
           ROUND(distance, 4) AS distance
    FROM VECTOR_SEARCH(
      TABLE `{DATASET}.product_embeddings`, 'ml_generate_embedding_result',
      (SELECT ml_generate_embedding_result FROM ML.GENERATE_EMBEDDING(
         MODEL `{DATASET}.embedding_model`, (SELECT @q AS content),
         STRUCT(TRUE AS flatten_json_output, 'RETRIEVAL_QUERY' AS task_type))),
      top_k => 12, distance_type => 'COSINE')
    JOIN `{DATASET}.products` p ON p.product_id = base.product_id
    LEFT JOIN stocked st ON st.product_id = p.product_id
    WHERE (@line = '' OR p.line = @line OR p.line = 'Unisex')
      AND (@maxp = 0 OR p.price_gbp <= @maxp)
    ORDER BY distance
    LIMIT {k}
    """
    rows = _rows(sql, [P("q", "STRING", query), P("line", "STRING", line or ""),
                       P("maxp", "FLOAT64", float(max_price_gbp or 0))])
    best = min((r["distance"] for r in rows), default=1.0)
    _log_query(query, best)
    out = {"status": "ok", "source": "BigQuery vector search", "products": _clean(rows)}
    if best > MATCH_THRESHOLD:
        out["note"] = "No close match in the collection. Say so honestly; YeYo logs this as unmet demand."
    return out


MATCH_THRESHOLD = float(os.environ.get("YEYO_MATCH_THRESHOLD", "0.45"))
CHANNEL = os.environ.get("YEYO_CHANNEL", "website")


def _log_query(query: str, best: float) -> None:
    """Every request is first-party demand data. Logged off the main path."""
    import threading

    def go():
        try:
            _rows(f"""INSERT INTO `{DATASET}.concierge_log` (logged_at, channel, query, best_distance, matched)
                      VALUES (CURRENT_TIMESTAMP(), @c, @q, @d, @m)""",
                  [P("c", "STRING", CHANNEL), P("q", "STRING", query[:300]), P("d", "FLOAT64", float(best)),
                   P("m", "BOOL", best <= MATCH_THRESHOLD)])
        except Exception:  # logging must never break the conversation
            pass
    threading.Thread(target=go, daemon=True).start()


def fit_advice(product_id: int, size: str = "") -> dict:
    """How a piece fits, learned from what members kept and returned. Use it
    before recommending a size, so the member gets it right first time.

    Args:
        product_id: The YeYo product ID.
        size: Optional size the member is considering.

    Returns:
        A dict with the return rate, the main return reasons and a sizing tip.
    """
    rows = _rows(f"""
      WITH sold AS (SELECT COUNT(*) AS n FROM `{DATASET}.order_items` WHERE product_id = @p),
           ret AS (SELECT reason_category, COUNT(*) AS n, ANY_VALUE(reason) AS example
                   FROM `{DATASET}.returns` WHERE product_id = @p GROUP BY 1)
      SELECT (SELECT n FROM sold) AS sold, reason_category, n, example FROM ret ORDER BY n DESC""",
                 [P("p", "INT64", product_id)])
    sold = rows[0]["sold"] if rows else 0
    returned = sum(r["n"] for r in rows)
    fit = {r["reason_category"]: r["n"] for r in rows}
    small, big, long_ = fit.get("too small", 0), fit.get("too big", 0), fit.get("too long", 0)
    tip = "True to size."
    if returned and small / returned > 0.4:
        tip = "Runs small: members usually size up."
    elif returned and big / returned > 0.4:
        tip = "Runs large: members usually size down."
    elif returned and long_ / returned > 0.4:
        tip = "Cut long: worth checking the length if you're petite."
    return {"status": "ok", "product_id": product_id, "size_asked": size, "sold": sold, "returned": returned,
            "return_rate_pct": round(100 * returned / sold) if sold else None,
            "reasons": _clean(rows), "tip": tip, "source": "orders and returns in BigQuery"}


def product_details(product_id: int) -> dict:
    """Full details of one piece: materials, where and by whom it was made, its
    environmental footprint, care, and live stock by size.

    Args:
        product_id: The YeYo product ID.

    Returns:
        A dict describing the piece, including traceability and impact.
    """
    r = _rows(f"SELECT * FROM `{DATASET}.products` WHERE product_id = @p", [P("p", "INT64", product_id)])
    if not r:
        return {"status": "not_found", "product_id": product_id}
    stock = _rows(f"SELECT size, units, updated_at FROM `{DATASET}.stock` WHERE product_id = @p ORDER BY size",
                  [P("p", "INT64", product_id)])
    return {"status": "ok", "product": _clean(r)[0], "stock_by_size": _clean(stock)}


def check_availability(product_id: int, size: str = "") -> dict:
    """Checks live stock for a piece, in one size or all sizes.

    Args:
        product_id: The YeYo product ID.
        size: Optional size, for example "S", "UK 10", "32" or "38".

    Returns:
        A dict with units in stock per size and when stock was last updated.
    """
    rows = _rows(f"""SELECT p.name, p.colour, p.price_gbp, s.size, s.units, s.updated_at
                     FROM `{DATASET}.products` p JOIN `{DATASET}.stock` s USING (product_id)
                     WHERE p.product_id = @p AND (@s = '' OR s.size = @s) ORDER BY s.size""",
                 [P("p", "INT64", product_id), P("s", "STRING", size or "")])
    if not rows:
        return {"status": "not_found", "product_id": product_id, "size": size}
    return {"status": "ok", "product_id": product_id, "stock": _clean(rows)}


def pairs_well_with(product_id: int) -> dict:
    """Pieces members most often buy together with this one, learned from
    YeYo's orders in BigQuery. Use it for a single, well-judged suggestion.

    Args:
        product_id: The piece the member is buying or has just chosen.

    Returns:
        A dict with up to three companion pieces, how often they're bought
        together, and sizes in stock.
    """
    rows = _rows(f"""
      WITH base AS (SELECT DISTINCT order_id FROM `{DATASET}.order_items` WHERE product_id = @p),
           stocked AS (SELECT product_id, ARRAY_AGG(STRUCT(size, units) ORDER BY size) AS in_stock
                  FROM `{DATASET}.stock` WHERE units > 0 GROUP BY product_id),
           pairs AS (
             SELECT p.product_id, p.name, p.line, p.colour, p.price_gbp,
                    COUNT(DISTINCT i.order_id) AS bought_together,
                    ROUND(100 * COUNT(DISTINCT i.order_id) / (SELECT COUNT(*) FROM base)) AS attach_pct
             FROM `{DATASET}.order_items` i JOIN base USING (order_id)
             JOIN `{DATASET}.products` p ON p.product_id = i.product_id
             WHERE i.product_id != @p
             GROUP BY 1,2,3,4,5 HAVING bought_together >= 2)
      SELECT pairs.*, IFNULL(st.in_stock, []) AS in_stock
      FROM pairs LEFT JOIN stocked st USING (product_id)
      ORDER BY bought_together DESC LIMIT 3""",
                 [P("p", "INT64", product_id)])
    return {"status": "ok", "for_product_id": product_id, "products": _clean(rows),
            "source": "orders in BigQuery (bought together)"}


# ------------------------------------------------------------ the signed-in member

def my_profile(tool_context: ToolContext) -> dict:
    """The signed-in member's profile: tier, sizes, preferences, stylist and
    recent orders. Use it to personalise advice.

    Returns:
        A dict with the member's profile and their five most recent orders.
    """
    m = _member(tool_context)
    prof = _rows(f"SELECT * EXCEPT(email) FROM `{DATASET}.members` WHERE member_id = @m", [P("m", "STRING", m)])
    orders = _rows(f"""SELECT o.order_id, o.status, DATE(o.placed_at) AS placed, o.total_gbp,
                              ARRAY_AGG(p.name) AS pieces
                       FROM `{DATASET}.orders` o JOIN `{DATASET}.order_items` i USING (order_id)
                       JOIN `{DATASET}.products` p USING (product_id)
                       WHERE o.member_id = @m GROUP BY 1,2,3,4 ORDER BY placed DESC LIMIT 5""",
                   [P("m", "STRING", m)])
    return {"status": "ok", "profile": _clean(prof)[0] if prof else {}, "recent_orders": _clean(orders)}


def get_order_status(order_id: str) -> dict:
    """Looks up one of the signed-in member's orders.

    Args:
        order_id: The order reference, for example "YO-20481".

    Returns:
        A dict with status, dates and the pieces in the order.
    """
    o = _rows(f"SELECT * FROM `{DATASET}.orders` WHERE order_id = @o", [P("o", "STRING", order_id)])
    if not o:
        return {"status": "not_found", "order_id": order_id}
    items = _rows(f"""SELECT p.name, p.colour, i.size, i.price_gbp FROM `{DATASET}.order_items` i
                      JOIN `{DATASET}.products` p USING (product_id) WHERE i.order_id = @o""",
                  [P("o", "STRING", order_id)])
    return {"status": "ok", "order": _clean(o)[0], "items": _clean(items)}


def impact_receipt(order_id: str) -> dict:
    """The environmental footprint of one of the member's orders, piece by
    piece, from YeYo's traceability data.

    Args:
        order_id: The order reference.

    Returns:
        A dict with CO2 and water per piece and in total, and where each was made.
    """
    rows = _rows(f"""SELECT p.name, p.colour, p.made_in, p.mill, p.traceability_pct, p.co2_kg, p.water_l
                     FROM `{DATASET}.order_items` i JOIN `{DATASET}.products` p USING (product_id)
                     WHERE i.order_id = @o""", [P("o", "STRING", order_id)])
    if not rows:
        return {"status": "not_found", "order_id": order_id}
    return {"status": "ok", "order_id": order_id, "pieces": _clean(rows),
            "total_co2_kg": round(sum(r["co2_kg"] for r in rows), 1),
            "total_water_l": int(sum(r["water_l"] for r in rows)),
            "promise": "Free repairs for as long as you own it: the lowest-impact piece is the one you keep."}


def arrange_return(order_id: str, reason: str, collection_date: str, tool_context: ToolContext) -> dict:
    """Arranges a free courier collection to return a delivered order.

    Args:
        order_id: The order to return.
        reason: The member's reason.
        collection_date: Collection date as YYYY-MM-DD (any weekday in the next 14 days).

    Returns:
        A dict with the return reference and collection date.
    """
    ref = _ref("RET")
    _rows(f"""INSERT INTO `{DATASET}.returns` (return_id, order_id, member_id, reason, collection_date, created_at)
              VALUES (@r, @o, @m, @why, @d, CURRENT_TIMESTAMP())""",
          [P("r", "STRING", ref), P("o", "STRING", order_id), P("m", "STRING", _member(tool_context)),
           P("why", "STRING", reason), P("d", "DATE", dt.date.fromisoformat(collection_date))])
    return {"status": "ok", "return_id": ref, "collection_date": collection_date,
            "refund": "Within 5 working days of the piece reaching us", "written_to": f"{DATASET}.returns"}


def reserve_item(product_id: int, size: str, tool_context: ToolContext) -> dict:
    """Holds a piece in the member's size for 48 hours, free of charge.

    Args:
        product_id: The YeYo product ID.
        size: The size to hold.

    Returns:
        A dict with the hold reference and when it expires.
    """
    return _hold(_member(tool_context), product_id, size, "concierge")


def _hold(member_id: str, product_id: int, size: str, channel: str) -> dict:
    ref = _ref("HOLD")
    expires = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=48)
    _rows(f"""INSERT INTO `{DATASET}.holds` (hold_id, member_id, product_id, size, channel, created_at, expires_at)
              VALUES (@h, @m, @p, @s, @c, CURRENT_TIMESTAMP(), @x)""",
          [P("h", "STRING", ref), P("m", "STRING", member_id), P("p", "INT64", product_id),
           P("s", "STRING", size), P("c", "STRING", channel), P("x", "TIMESTAMP", expires)])
    return {"status": "ok", "hold_id": ref, "expires_at": expires.isoformat(timespec="minutes")}


def book_appointment(kind: str, preferred_slot: str, tool_context: ToolContext) -> dict:
    """Books a free video appointment with the member's stylist.

    Args:
        kind: "fit call" (15 minutes, sizing help) or "styling session" (45 minutes).
        preferred_slot: The member's preferred day and time, in their words.

    Returns:
        A dict with the booking reference and the stylist's name.
    """
    m = _member(tool_context)
    prof = _rows(f"SELECT stylist FROM `{DATASET}.members` WHERE member_id = @m", [P("m", "STRING", m)])
    stylist = prof[0]["stylist"] if prof else "the next available stylist"
    ref = _ref("APT")
    _rows(f"""INSERT INTO `{DATASET}.appointments` (appointment_id, member_id, kind, slot, stylist, channel, created_at)
              VALUES (@a, @m, @k, @s, @st, 'concierge', CURRENT_TIMESTAMP())""",
          [P("a", "STRING", ref), P("m", "STRING", m), P("k", "STRING", kind),
           P("s", "STRING", preferred_slot), P("st", "STRING", stylist)])
    return {"status": "ok", "appointment_id": ref, "stylist": stylist, "slot": preferred_slot,
            "note": "The stylist confirms the exact time by email within the hour."}


def request_repair(product_id: int, issue: str, tool_context: ToolContext) -> dict:
    """Books a free repair for a YeYo piece the member owns (seams, buttons,
    zips, resoling, re-waxing).

    Args:
        product_id: The piece to repair.
        issue: What needs fixing.

    Returns:
        A dict with the repair reference and next steps.
    """
    ref = _ref("REP")
    _rows(f"""INSERT INTO `{DATASET}.repairs` (repair_id, member_id, product_id, issue, created_at)
              VALUES (@r, @m, @p, @i, CURRENT_TIMESTAMP())""",
          [P("r", "STRING", ref), P("m", "STRING", _member(tool_context)), P("p", "INT64", product_id),
           P("i", "STRING", issue)])
    return {"status": "ok", "repair_id": ref, "next_step": "A prepaid label is on its way by email."}


def prepare_checkout(product_ids: list[int], sizes: list[str], tool_context: ToolContext) -> dict:
    """Prepares an order for the signed-in member to approve. Nothing is bought
    until the member taps Approve on their own screen.

    Use only after the member has clearly said yes ("buy it", "go ahead",
    "get me both"). List the pieces and sizes in the same order.

    Args:
        product_ids: The YeYo product IDs to buy.
        sizes: The size for each piece, in the same order.

    Returns:
        The basket with prices, delivery and total, awaiting the member's approval.
    """
    lines, total = [], 0.0
    for pid, size in zip(product_ids, sizes):
        r = _rows(f"""SELECT p.product_id, p.name, p.colour, p.price_gbp, IFNULL(s.units, 0) AS units
                      FROM `{DATASET}.products` p LEFT JOIN `{DATASET}.stock` s
                        ON s.product_id = p.product_id AND s.size = @s
                      WHERE p.product_id = @p""", [P("p", "INT64", int(pid)), P("s", "STRING", size)])
        if not r:
            return {"status": "not_found", "product_id": pid}
        row = r[0]
        lines.append({"product_id": int(pid), "name": row["name"], "colour": row["colour"], "size": size,
                      "price_gbp": float(row["price_gbp"]), "in_stock": int(row["units"]) > 0})
        total += float(row["price_gbp"])
    m = _rows(f"SELECT email FROM `{DATASET}.members` WHERE member_id = @m", [P("m", "STRING", _member(tool_context))])
    return {"status": "awaiting_member_approval", "member_email": m[0]["email"] if m else "",
            "line_items": lines, "delivery": "Complimentary next-day delivery", "total_gbp": total,
            "note": "The member approves on screen. Tell them the total and that nothing is charged until they approve."}


def handover_to_stylist(reason: str, tool_context: ToolContext) -> dict:
    """Passes the conversation to a human stylist, with the full context.

    Args:
        reason: Why a person should take over, in one sentence.

    Returns:
        A dict with the ticket reference and expected response time.
    """
    ref = _ref("TKT")
    _rows(f"""INSERT INTO `{DATASET}.handovers` (ticket_id, member_id, reason, channel, created_at)
              VALUES (@t, @m, @r, 'concierge', CURRENT_TIMESTAMP())""",
          [P("t", "STRING", ref), P("m", "STRING", _member(tool_context)), P("r", "STRING", reason)])
    return {"status": "ok", "ticket_id": ref, "response": "A stylist will reply in this chat within 10 minutes."}


# ------------------------------------------------------------ for other agents (A2A)

def reserve_for_member(member_email: str, product_id: int, size: str) -> dict:
    """Holds a piece for 48 hours for an identified YeYo member, on behalf of
    their personal agent. The member must already have a YeYo account.

    Args:
        member_email: The member's email address, as linked to their agent.
        product_id: The YeYo product ID.
        size: The size to hold.

    Returns:
        A dict with the hold reference and the checkout address for completing
        the purchase with the member's consent.
    """
    m = member_by_email(member_email)
    out = _hold(m["member_id"] if m else "unknown", product_id, size, "agent")
    out["checkout"] = "Create a checkout session at /ucp/checkout-sessions; the member must approve it."
    return out


SHOPPER_TOOLS = [search_products, product_details, check_availability, fit_advice, pairs_well_with, my_profile, get_order_status,
                 impact_receipt, arrange_return, reserve_item, prepare_checkout, book_appointment, request_repair, handover_to_stylist]
AGENT_TOOLS = [search_products, product_details, check_availability, fit_advice, pairs_well_with, reserve_for_member]
