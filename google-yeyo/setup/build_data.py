"""Build YeYo's BigQuery data: catalogue, stock by size, members, orders and the
service tables the concierge writes to (holds, appointments, returns, repairs,
handovers). Deterministic, so every rebuild gives the same demo.

Usage (from the google-yeyo folder):  python setup/build_data.py --project MY_PROJECT
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import random

from google.cloud import bigquery

ROOT = pathlib.Path(__file__).resolve().parents[1]
CAT = json.loads((ROOT / "data" / "catalogue.json").read_text())

FIRST = ["Olivia", "Noah", "Isla", "Oscar", "Freya", "Arthur", "Maya", "Leo", "Ava", "Theo", "Zara", "Felix",
         "Grace", "Hugo", "Elsie", "Jude", "Nina", "Rafael", "Clara", "Sami", "Iris", "Kai", "Lena", "Omar",
         "Rosa", "Ezra", "Mei", "Tom", "Anya", "Ben", "Priya", "Luca", "Hana", "Will", "Sara", "Max", "Ada", "Finn"]
LAST = ["Clarke", "Patel", "Nowak", "Bennett", "Moreau", "Hughes", "Sato", "Ahmed", "Lindqvist", "Russo", "Kelly",
        "Fischer", "Osei", "Walsh", "Novak", "Grant", "Duarte", "Mensah", "Berg", "Shah"]
CITIES = ["London", "London", "London", "Manchester", "Edinburgh", "Bristol", "Leeds", "Dublin", "Paris",
          "Stockholm", "Amsterdam", "New York"]
TIERS = ["Member"] * 6 + ["Circle"] * 2
# Pieces members tend to buy together (the concierge's "pairs well with" learns from orders, not from this list)
PAIRS = {1001: 1023, 1002: 1023, 1005: 1012, 1006: 1018, 1007: 1017, 1011: 1016, 1016: 1011, 1017: 1007,
         1021: 1026, 1022: 1019, 1019: 1022, 1003: 1025, 1004: 1010, 1008: 1023, 1013: 1018}


def schema(**cols):
    return [bigquery.SchemaField(k, v) for k, v in cols.items()]


TABLES = {
    "products": schema(product_id="INT64", name="STRING", line="STRING", category="STRING", colour="STRING",
                       price_gbp="FLOAT64", material="STRING", mill="STRING", made_in="STRING",
                       traceability_pct="INT64", co2_kg="FLOAT64", water_l="INT64", care="STRING",
                       sizes="STRING", description="STRING", new_in="BOOL"),
    "stock": schema(product_id="INT64", size="STRING", units="INT64", updated_at="TIMESTAMP"),
    "members": schema(member_id="STRING", name="STRING", email="STRING", tier="STRING", city="STRING",
                      size_tops="STRING", size_bottoms="STRING", size_shoes="STRING", preferences="STRING",
                      stylist="STRING", member_since="DATE"),
    "orders": schema(order_id="STRING", member_id="STRING", status="STRING", channel="STRING",
                     placed_at="TIMESTAMP", shipped_at="TIMESTAMP", delivered_at="TIMESTAMP", total_gbp="FLOAT64"),
    "order_items": schema(order_id="STRING", product_id="INT64", size="STRING", price_gbp="FLOAT64"),
    "holds": schema(hold_id="STRING", member_id="STRING", product_id="INT64", size="STRING", channel="STRING",
                    created_at="TIMESTAMP", expires_at="TIMESTAMP"),
    "appointments": schema(appointment_id="STRING", member_id="STRING", kind="STRING", slot="STRING",
                           stylist="STRING", channel="STRING", created_at="TIMESTAMP"),
    "returns": schema(return_id="STRING", order_id="STRING", member_id="STRING", product_id="INT64", size="STRING",
                      reason="STRING", reason_category="STRING", collection_date="DATE", created_at="TIMESTAMP"),
    "wishlist": schema(member_id="STRING", product_id="INT64", size="STRING", note="STRING", created_at="TIMESTAMP"),
    "concierge_log": schema(logged_at="TIMESTAMP", channel="STRING", query="STRING", best_distance="FLOAT64",
                            matched="BOOL"),
    "repairs": schema(repair_id="STRING", member_id="STRING", product_id="INT64", issue="STRING",
                      created_at="TIMESTAMP"),
    "handovers": schema(ticket_id="STRING", member_id="STRING", reason="STRING", channel="STRING",
                        created_at="TIMESTAMP"),
}


def ts(d: dt.datetime | None):
    return d.strftime("%Y-%m-%d %H:%M:%S") if d else None


def build_rows(now: dt.datetime) -> dict[str, list[dict]]:
    rnd = random.Random(7)
    products = []
    for p in CAT["products"]:
        products.append({**{k: p[k] for k in ("product_id", "name", "line", "category", "colour", "price_gbp",
                                              "material", "mill", "made_in", "traceability_pct", "co2_kg",
                                              "water_l", "care", "description", "new_in")},
                         "sizes": ",".join(p["sizes"])})

    stock = []
    for p in CAT["products"]:
        for s in p["sizes"]:
            units = rnd.choice([0, 2, 3, 4, 6, 8, 9, 12, 14])
            stock.append({"product_id": p["product_id"], "size": s, "units": units, "updated_at": ts(now)})
    # make the demo member's sizes available on the pieces the demo leans on
    for row in stock:
        if (row["product_id"], row["size"]) in {(1002, "S"), (1002, "M"), (1005, "S"), (1007, "S"), (1008, "S"),
                                                 (1017, "UK 10"), (1019, "S"), (1022, "38")}:
            row["units"] = max(row["units"], 3)

    members = [CAT["demo_member"], CAT["other_member"]]
    for i in range(38):
        n = f"{FIRST[i % len(FIRST)]} {LAST[(i * 7) % len(LAST)]}"
        women = i % 2 == 0
        members.append({
            "member_id": f"M-{1003 + i}", "name": n,
            "email": n.lower().replace(" ", ".") + "@example.com",
            "tier": rnd.choice(TIERS), "city": rnd.choice(CITIES),
            "size_tops": rnd.choice(["XS", "S", "M"] if women else ["M", "L", "XL"]),
            "size_bottoms": rnd.choice(["UK 8", "UK 10", "UK 12"] if women else ["30", "32", "34"]),
            "size_shoes": rnd.choice(["37", "38", "39"] if women else ["42", "43", "44"]),
            "preferences": rnd.choice(["Neutrals, natural fibres.", "Navy and grey. Workwear.",
                                       "Black and ecru. Minimal.", "Earth tones. Knitwear."]),
            "stylist": rnd.choice(CAT["stylists"]),
            "member_since": f"20{rnd.randint(19, 25)}-{rnd.randint(1, 12):02d}-{rnd.randint(1, 28):02d}",
        })

    orders, items = [], []
    plist = CAT["products"]

    def add_order(oid, member, prods, placed, status, channel="web"):
        shipped = placed + dt.timedelta(days=1) if status in ("Shipped", "Delivered", "Returned") else None
        delivered = placed + dt.timedelta(days=2) if status in ("Delivered", "Returned") else None
        total = 0.0
        for p, size in prods:
            items.append({"order_id": oid, "product_id": p["product_id"], "size": size, "price_gbp": p["price_gbp"]})
            total += p["price_gbp"]
        orders.append({"order_id": oid, "member_id": member, "status": status, "channel": channel,
                       "placed_at": ts(placed), "shipped_at": ts(shipped), "delivered_at": ts(delivered),
                       "total_gbp": total})

    byid = {p["product_id"]: p for p in plist}
    # The demo member's orders, used in the run of show
    add_order("YO-20481", "M-1001", [(byid[1007], "S")], now - dt.timedelta(days=6), "Delivered")
    add_order("YO-20513", "M-1001", [(byid[1017], "UK 10")], now - dt.timedelta(days=1), "Shipped")
    add_order("YO-19870", "M-1001", [(byid[1002], "S"), (byid[1023], "One size")], now - dt.timedelta(days=60),
              "Delivered", "concierge")
    # Another member's order, for the "own orders only" guardrail
    add_order("YO-20377", "M-1002", [(byid[1004], "L")], now - dt.timedelta(days=9), "Delivered")

    n = 20000
    for _ in range(360):
        m = rnd.choice(members[2:])["member_id"]
        picks = rnd.sample(plist, rnd.choice([1, 1, 1, 2, 2, 3]))
        for p in list(picks):  # members buy some pieces together; this is what the upsell learns from
            partner = PAIRS.get(p["product_id"])
            if partner and rnd.random() < 0.55 and all(q["product_id"] != partner for q in picks):
                picks.append(byid[partner])
        prods = [(p, rnd.choice(p["sizes"])) for p in picks]
        placed = now - dt.timedelta(days=rnd.randint(3, 365), hours=rnd.randint(0, 23))
        status = rnd.choice(["Delivered"] * 8 + ["Returned"])
        add_order(f"YO-{n}", m, prods, placed, status, rnd.choice(["web"] * 8 + ["concierge"] * 2))
        n += 1
    # Return reasons: fit is the main driver, and some pieces have a known fit pattern
    fit_pattern = {1002: ("too small", "Tight across the shoulders; I'd size up."),
                   1016: ("too small", "Waist runs small, as raw denim does before it stretches."),
                   1021: ("too big", "Roomy in the heel; half a size down would have been right."),
                   1005: ("too big", "Generous through the body."),
                   1019: ("too long", "Longer than expected on me; I'm 5ft 3.")}
    generic = [("changed mind", "Changed my mind."), ("colour", "The colour was darker than on screen."),
               ("too small", "A little snug."), ("too big", "A little loose."), ("quality", "Pulled thread at the cuff.")]
    returns = []
    by_order = {}
    for it in items:
        by_order.setdefault(it["order_id"], []).append(it)
    k = 1
    for o in orders:
        if o["status"] != "Returned":
            continue
        it = rnd.choice(by_order[o["order_id"]])
        cat, why = fit_pattern[it["product_id"]] if it["product_id"] in fit_pattern and rnd.random() < 0.8 \
            else rnd.choice(generic)
        returns.append({"return_id": f"RET-H{k:04d}", "order_id": o["order_id"], "member_id": o["member_id"],
                        "product_id": it["product_id"], "size": it["size"], "reason": why, "reason_category": cat,
                        "collection_date": o["delivered_at"][:10], "created_at": o["delivered_at"]})
        k += 1
    # extra history on the fit-pattern pieces so the advice has evidence behind it
    for pid, (cat, why) in fit_pattern.items():
        for j in range(6):
            p = byid[pid]
            returns.append({"return_id": f"RET-F{pid}{j}", "order_id": f"YO-H{pid}{j}", "member_id": rnd.choice(members[2:])["member_id"],
                            "product_id": pid, "size": rnd.choice(p["sizes"]), "reason": why, "reason_category": cat,
                            "collection_date": ts(now - dt.timedelta(days=20 + j * 9))[:10],
                            "created_at": ts(now - dt.timedelta(days=20 + j * 9))})

    # Back-in-stock requests: some now match stock, for the stylist's list
    in_stock = {(r["product_id"], r["size"]) for r in stock if r["units"] > 0}
    wishlist = [{"member_id": "M-1001", "product_id": 1008, "size": "S", "note": "Oatmeal cashmere for Paris",
                 "created_at": ts(now - dt.timedelta(days=12))}]
    for m in members[2:14]:
        p = rnd.choice(plist)
        size = rnd.choice(p["sizes"])
        wishlist.append({"member_id": m["member_id"], "product_id": p["product_id"], "size": size,
                         "note": "Back-in-stock alert", "created_at": ts(now - dt.timedelta(days=rnd.randint(2, 40)))})

    # What members asked the concierge for, including things YeYo doesn't make
    asked = [("a warm coat for Paris in January", True), ("merino jumper that doesn't itch", True),
             ("selvedge jeans, slim", True), ("a linen suit for a summer wedding", False),
             ("navy raincoat with a hood", False), ("petite wide-leg trousers", False),
             ("vegan leather boots", False), ("linen trousers for men", False),
             ("children's knitwear", False), ("a lightweight packable rain jacket", False),
             ("cashmere for travel", True), ("work shirts that don't need ironing", True),
             ("navy raincoat", False), ("tall sizes in trousers", False), ("linen suit", False)]
    log = []
    for i in range(160):
        q, ok = asked[i % len(asked)] if i % 3 else asked[rnd.randrange(len(asked))]
        log.append({"logged_at": ts(now - dt.timedelta(hours=rnd.randint(1, 24 * 28))),
                    "channel": rnd.choice(["website", "website", "website", "agent"]), "query": q,
                    "best_distance": round(rnd.uniform(0.18, 0.33) if ok else rnd.uniform(0.47, 0.62), 3),
                    "matched": ok})
    return {"products": products, "stock": stock, "members": members, "orders": orders, "order_items": items,
            "returns": returns, "wishlist": wishlist, "concierge_log": log}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--dataset", default="yeyo")
    a = ap.parse_args()
    client = bigquery.Client(project=a.project)
    ds = bigquery.Dataset(f"{a.project}.{a.dataset}")
    ds.location = "US"
    ds.description = "YeYo demo: catalogue, stock, members, orders and concierge service tables"
    client.create_dataset(ds, exists_ok=True)

    rows = build_rows(dt.datetime.now(dt.timezone.utc).replace(microsecond=0, tzinfo=None))
    for table, sch in TABLES.items():
        ref = f"{a.project}.{a.dataset}.{table}"
        data = rows.get(table, [])
        job = client.load_table_from_json(
            data, ref,
            job_config=bigquery.LoadJobConfig(schema=sch, write_disposition="WRITE_TRUNCATE"),
        ) if data else None
        if job:
            job.result()
        else:  # empty service table: create (or empty) it
            client.delete_table(ref, not_found_ok=True)
            client.create_table(bigquery.Table(ref, schema=sch))
        print(f"  {table:13} {len(data):5} rows")


if __name__ == "__main__":
    main()
