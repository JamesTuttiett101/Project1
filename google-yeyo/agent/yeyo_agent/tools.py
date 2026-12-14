"""Tools the YeYo shopping assistant can call.

Every tool reads or writes YeYo's own data in BigQuery. Nothing is hard-coded:
the model decides which tool to call, with which arguments, at run time.
"""
from __future__ import annotations

import os
import uuid
from functools import lru_cache
from typing import Any

from google.cloud import bigquery

DATASET = os.environ.get("YEYO_DATASET", "")  # e.g. my-project.yeyo


@lru_cache(maxsize=1)
def _bq() -> bigquery.Client:
    return bigquery.Client(project=os.environ.get("GOOGLE_CLOUD_PROJECT"))


def _rows(sql: str, params: list[bigquery.ScalarQueryParameter]) -> list[dict[str, Any]]:
    job = _bq().query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params))
    return [dict(r) for r in job.result()]


def _clean(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Make BigQuery rows JSON-friendly for the model."""
    out = []
    for r in rows:
        out.append({k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()})
    return out


def order_owner(order_id: int) -> int | None:
    """Used by the guardrail: which customer owns this order?"""
    rows = _rows(
        f"SELECT user_id FROM `{DATASET}.orders` WHERE order_id = @o",
        [bigquery.ScalarQueryParameter("o", "INT64", order_id)],
    )
    return rows[0]["user_id"] if rows else None


# ---------------------------------------------------------------- tools


def search_products(query: str, max_results: int = 5) -> dict:
    """Finds YeYo products that match what the customer is looking for.

    Runs a semantic (vector) search over the product catalogue in BigQuery and
    returns live price and stock for each match.

    Args:
        query: What the customer wants, in their own words.
        max_results: How many products to return, between 1 and 10.

    Returns:
        A dict with a list of matching products, best match first.
    """
    k = max(1, min(int(max_results), 10))
    sql = f"""
    SELECT base.product_id, p.name, p.brand, p.category, p.retail_price,
           IFNULL(s.units_in_stock, 0) AS units_in_stock, ROUND(distance, 4) AS distance
    FROM VECTOR_SEARCH(
      TABLE `{DATASET}.product_embeddings`, 'ml_generate_embedding_result',
      (SELECT ml_generate_embedding_result FROM ML.GENERATE_EMBEDDING(
         MODEL `{DATASET}.embedding_model`, (SELECT @q AS content),
         STRUCT(TRUE AS flatten_json_output, 'RETRIEVAL_QUERY' AS task_type))),
      top_k => {k}, distance_type => 'COSINE')
    JOIN `{DATASET}.products` p ON p.product_id = base.product_id
    LEFT JOIN `{DATASET}.stock` s ON s.product_id = base.product_id
    ORDER BY distance
    """
    rows = _rows(sql, [bigquery.ScalarQueryParameter("q", "STRING", query)])
    return {"status": "ok", "source": "BigQuery vector search", "products": _clean(rows)}


def check_stock(product_id: int) -> dict:
    """Checks live stock and price for one product.

    Args:
        product_id: The YeYo product ID.

    Returns:
        A dict with the product name, price, units in stock and when stock was last updated.
    """
    rows = _rows(
        f"""SELECT p.product_id, p.name, p.retail_price, IFNULL(s.units_in_stock, 0) AS units_in_stock,
                   s.updated_at
            FROM `{DATASET}.products` p LEFT JOIN `{DATASET}.stock` s USING (product_id)
            WHERE p.product_id = @p""",
        [bigquery.ScalarQueryParameter("p", "INT64", product_id)],
    )
    if not rows:
        return {"status": "not_found", "product_id": product_id}
    return {"status": "ok", **_clean(rows)[0]}


def get_order_status(order_id: int) -> dict:
    """Looks up the status of one of the signed-in customer's orders.

    Args:
        order_id: The order number the customer gives.

    Returns:
        A dict with the order status, dates and the items in it.
    """
    order = _rows(
        f"""SELECT order_id, status, num_of_item, created_at, shipped_at, delivered_at, returned_at
            FROM `{DATASET}.orders` WHERE order_id = @o""",
        [bigquery.ScalarQueryParameter("o", "INT64", order_id)],
    )
    if not order:
        return {"status": "not_found", "order_id": order_id}
    items = _rows(
        f"""SELECT oi.product_id, p.name, oi.sale_price, oi.status
            FROM `{DATASET}.order_items` oi JOIN `{DATASET}.products` p USING (product_id)
            WHERE oi.order_id = @o""",
        [bigquery.ScalarQueryParameter("o", "INT64", order_id)],
    )
    return {"status": "ok", "order": _clean(order)[0], "items": _clean(items)}


def start_return(order_id: int, reason: str) -> dict:
    """Starts a return for one of the signed-in customer's delivered orders.

    Args:
        order_id: The order to return.
        reason: The customer's reason for returning it.

    Returns:
        A dict with the return reference.
    """
    user_id = order_owner(order_id)
    return_id = "RET-" + uuid.uuid4().hex[:8].upper()
    _rows(
        f"""INSERT INTO `{DATASET}.returns` (return_id, order_id, user_id, reason, created_at)
            VALUES (@r, @o, @u, @why, CURRENT_TIMESTAMP())""",
        [
            bigquery.ScalarQueryParameter("r", "STRING", return_id),
            bigquery.ScalarQueryParameter("o", "INT64", order_id),
            bigquery.ScalarQueryParameter("u", "INT64", user_id),
            bigquery.ScalarQueryParameter("why", "STRING", reason),
        ],
    )
    return {"status": "ok", "return_id": return_id, "written_to": f"{DATASET}.returns"}


def apply_discount(percent: float, reason: str) -> dict:
    """Issues a one-off discount code to the signed-in customer.

    Company policy limits the discount; a guardrail enforces the limit before
    this tool runs.

    Args:
        percent: The discount, as a percentage (for example 10 for 10%).
        reason: Why the discount is being given.

    Returns:
        A dict with the discount code.
    """
    code = "YEYO-" + uuid.uuid4().hex[:6].upper()
    user_id = int(os.environ.get("YEYO_CUSTOMER_ID", "0") or 0)
    _rows(
        f"""INSERT INTO `{DATASET}.discounts` (code, user_id, percent, reason, created_at)
            VALUES (@c, @u, @p, @why, CURRENT_TIMESTAMP())""",
        [
            bigquery.ScalarQueryParameter("c", "STRING", code),
            bigquery.ScalarQueryParameter("u", "INT64", user_id),
            bigquery.ScalarQueryParameter("p", "FLOAT64", float(percent)),
            bigquery.ScalarQueryParameter("why", "STRING", reason),
        ],
    )
    return {"status": "ok", "code": code, "percent": percent}


ALL_TOOLS = [search_products, check_stock, get_order_status, start_return, apply_discount]
