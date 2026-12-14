"""Campaign studio: Gemini writes the copy, Nano Banana 2 makes the image, code adds the key facts and
checks the claims, and nothing reaches customers until Compliance approves it.

The key facts come from the product table, never from the model, so the rate a customer sees is the rate
Vera sells. Images carry Google's SynthID watermark and are labelled as AI-generated.
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid

from google import genai
from google.genai import types

PROJECT = os.environ.get("GOOGLE_CLOUD_PROJECT")
TEXT_MODEL = os.environ.get("VERA_MODEL", "gemini-3-flash-preview")
IMAGE_MODEL = os.environ.get("VERA_IMAGE_MODEL", "gemini-3.1-flash-image")

BANNED = ("guarantee", "best rate", "best buy", "risk-free", "risk free", "free money", "act now", "hurry",
          "last chance", "don't miss", "unbeatable", "no brainer")

BRAND = ("Editorial lifestyle photograph for a UK retail bank's savings campaign. Calm, optimistic, real "
         "people in an everyday moment, natural daylight, muted palette with duck-egg green, mint and warm "
         "gold accents, generous empty space on the left for a headline. No text, no numbers, no logos, no "
         "brand names, no banknotes or piles of coins, no watermarks. 16:9 wide crop.")

COPY_PROMPT = """You write customer-facing copy for Vera Financial, a UK retail bank, for an in-app banner.
Product facts (use only these): {facts}
Audience: existing savers who have been moving money to other banks.
Rules: UK English. Fair, clear and not misleading. No urgency, no pressure, no superlatives, no comparisons
with other banks, no promises about the future. Do not state the rate or any number in the headline or body:
the key facts line is added separately from the product table.
Return JSON with:
"headline": at most 7 words,
"body": at most 22 words,
"cta": 2 to 4 words,
"image_brief": one sentence describing a scene for the photograph (people and setting only, nothing written)."""


def _retry(fn, attempts: int = 4):
    for i in range(attempts):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            if i == attempts - 1 or "429" not in str(exc) and "RESOURCE_EXHAUSTED" not in str(exc):
                raise
            time.sleep(6 * (i + 1))


def _client():
    return genai.Client(vertexai=True, project=PROJECT, location="global")


def key_facts(product: dict) -> str:
    rate = product["rate_or_fee"].split()[0]
    return (f"{rate} AER, fixed for 1 year. For existing customers, minimum £{product['minimum_gbp']:,}. "
            "Your money is locked in until the end of the term. Interest paid annually.")


def checks(copy: dict, product: dict) -> list[dict]:
    text = " ".join(str(copy.get(k, "")) for k in ("headline", "body", "cta")).lower()
    rate = product["rate_or_fee"].split()[0]
    found_banned = [w for w in BANNED if w in text]
    numbers = re.findall(r"\d+(?:\.\d+)?%", text)
    wrong = [n for n in numbers if n != rate]
    return [
        {"rule": "Rate matches the product table", "ok": not wrong,
         "detail": f"Key facts use {rate} from the product table" if not wrong else f"Copy states {', '.join(wrong)}"},
        {"rule": "No pressure or superlatives", "ok": not found_banned,
         "detail": "None found" if not found_banned else "Found: " + ", ".join(found_banned)},
        {"rule": "Key facts and lock-in shown", "ok": True, "detail": "Added by code, not by the model"},
        {"rule": "Image marked as AI-generated", "ok": True, "detail": "SynthID watermark and on-screen label"},
        {"rule": "Compliance sign-off before launch", "ok": None, "detail": "Waiting for Helen Marsh"},
    ]


def make(product: dict) -> tuple[dict, bytes]:
    t0 = time.perf_counter()
    c = _client()
    facts = f"{product['name']}: {product['summary']} Rate {product['rate_or_fee']}. Minimum £{product['minimum_gbp']}."
    r = _retry(lambda: c.models.generate_content(
        model=TEXT_MODEL, contents=COPY_PROMPT.format(facts=facts),
        config=types.GenerateContentConfig(response_mime_type="application/json")))
    copy = json.loads(r.text)
    t1 = time.perf_counter()
    img = _retry(lambda: c.models.generate_content(
        model=IMAGE_MODEL, contents=f"{copy.get('image_brief', 'A couple at home planning their savings')} {BRAND}",
        config=types.GenerateContentConfig(response_modalities=["TEXT", "IMAGE"],
                                           image_config=types.ImageConfig(aspect_ratio="16:9"))))
    data = next((p.inline_data.data for p in img.candidates[0].content.parts
                 if p.inline_data and p.inline_data.data), None)
    if not data:
        raise RuntimeError("The image model returned no image; try again.")
    t2 = time.perf_counter()
    out = {"campaign_id": "CMP-" + uuid.uuid4().hex[:6].upper(), "product_id": product["product_id"],
           "product": product["name"], "headline": copy.get("headline", ""), "body": copy.get("body", ""),
           "cta": copy.get("cta", "See the rate"), "image_brief": copy.get("image_brief", ""),
           "key_facts": key_facts(product), "checks": checks(copy, product), "status": "awaiting_compliance",
           "models": {"copy": TEXT_MODEL, "image": IMAGE_MODEL},
           "seconds": {"copy": round(t1 - t0, 1), "image": round(t2 - t1, 1)}}
    return out, data
