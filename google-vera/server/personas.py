"""Persona images with Nano Banana 2 (Gemini 3.1 Flash Image), stored in the project's bucket.

All images are illustrative and AI-generated; Google's image models add a SynthID watermark.
"""
from __future__ import annotations

import functools
import os
import time

from google import genai
from google.genai import types

PROJECT = os.environ.get("GOOGLE_CLOUD_PROJECT")
IMAGE_MODEL = os.environ.get("VERA_IMAGE_MODEL", "gemini-3.1-flash-image")

STYLE = ("Natural editorial photograph, real person, not a stock photo smile, soft daylight, shallow depth of field, "
         "calm muted palette with duck-egg green and mint tones in the background, shot on a 50mm lens. "
         "No text, no logos, no brand names, no watermarks. Square crop, head and shoulders, subject looking "
         "slightly off camera.")

PERSONAS = {
    "sarah": "Sarah, 48, a warm and experienced bank branch colleague in a small Yorkshire market-town branch, "
             "neat navy cardigan and lanyard, standing behind a light wooden counter.",
    "tom": "Tom, 27, a friendly branch colleague and team champion, open-collar shirt, holding a tablet, in a "
           "bright modern bank branch.",
    "daniel": "Daniel, 39, a wealth advisor in a quiet meeting room, open-neck shirt and blazer, notebook on the "
              "table, approachable and thoughtful.",
    "priya": "Priya, 31, a contact centre colleague wearing a light headset, at a tidy desk in a modern open-plan "
             "office in Leeds, mid-conversation and smiling slightly.",
    "helen": "Helen, 55, head of model risk at a bank, short grey hair, glasses, in a glass-walled office, "
             "composed and attentive.",
    "margaret": "Margaret, 71, a retired teacher in a camel coat and silk scarf, standing at a bank branch "
                "counter with her handbag, bright and engaged.",
    "frank": "Frank, 79, a retired engineer in a cardigan, sitting at his kitchen table with a cup of tea, his "
             "daughter in her forties beside him with a reassuring hand on his arm. Dignified, calm, not frail.",
    "aisha": "Aisha, 34, and Ben, 36, a couple at their kitchen table looking at a phone together, about to buy "
             "their first home, hopeful.",
    "jordan": "Jordan, 29, a physiotherapist in a casual jacket, looking at his phone on a city street at dusk.",
    "callum": "A man in his mid twenties with short brown hair, wearing a navy crew-neck jumper, standing in a bright modern bank branch, friendly and at ease.",
    "grace": "Grace, 41, a ward sister in a navy coat over her uniform, at a bank counter after a shift, practical "
             "and warm.",
    "doreen": "Doreen, 84, a retired dressmaker in a lilac coat and knitted hat, at a bank counter holding a "
              "handbag, slightly uncertain but dignified.",
    "leah": "Leah, 19, a university student in a hoodie and denim jacket, holding her phone in a bank branch, "
            "thoughtful and a little overwhelmed.",
    "martin": "Martin, 58, an engineering manager in an open-neck shirt, sitting in a quiet meeting room with "
              "a folder of paperwork, attentive.",
    "patricia": "Patricia, 66, a retired administrator in a cardigan and pearl earrings, sitting in a quiet "
                "meeting room, careful and engaged.",
    "ellie": "Ellie, 26, a graphic designer with a tote bag, looking at her phone in a sunny studio.",
    "dean": "Dean, 38, a delivery driver in a work fleece, sitting in his van looking at his phone, tired but "
            "composed.",
}


@functools.cache  # one client per process: a throwaway client can be closed mid-call
def _client():
    return genai.Client(vertexai=True, project=PROJECT, location="global")


def _retry(fn, attempts: int = 4):
    """Retries Google's 'slow down' (429) with a growing pause; anything else is raised at once."""
    for i in range(attempts):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            if i == attempts - 1 or "429" not in str(exc) and "RESOURCE_EXHAUSTED" not in str(exc):
                raise
            time.sleep(8 * (i + 1))


def make(key: str) -> tuple[bytes, float]:
    t = time.perf_counter()
    for n in range(3):  # the model sometimes answers in text only; asking again, then more plainly, usually returns an image
        prompt = f"{PERSONAS[key]} {STYLE}" if n < 2 else f"Generate one square portrait photograph. {PERSONAS[key]}"
        r = _retry(lambda: _client().models.generate_content(
            model=IMAGE_MODEL, contents=prompt,
            config=types.GenerateContentConfig(response_modalities=["TEXT", "IMAGE"],
                                               image_config=types.ImageConfig(aspect_ratio="1:1"))))
        parts = (r.candidates[0].content.parts or []) if r.candidates and r.candidates[0].content else []
        for part in parts:
            if part.inline_data and part.inline_data.data:
                return part.inline_data.data, round(time.perf_counter() - t, 1)
    raise RuntimeError(f"The model returned no image for {key}; try again.")
