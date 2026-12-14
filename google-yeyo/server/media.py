"""Campaign media for the live service: Nano Banana 2, Nano Banana Pro, Veo.

Keeps the latest image and the multi-turn editing chat in memory, so the web
page can step through image, edit 1, edit 2 and video in order. The service
runs as a single instance, which keeps this simple.
"""
from __future__ import annotations

import functools
import os
import time

from google import genai
from google.genai import types

PROJECT = os.environ.get("GOOGLE_CLOUD_PROJECT")
IMAGE_FAST = os.environ.get("YEYO_IMAGE_MODEL", "gemini-3.1-flash-image")
IMAGE_PRO = os.environ.get("YEYO_IMAGE_PRO_MODEL", "gemini-3-pro-image")
VIDEO = os.environ.get("YEYO_VIDEO_MODEL", "veo-3.1-fast-generate-001")

EDIT_TURNS = {
    1: "Move this scene to a quiet Tokyo side street at dusk, light snow falling, warm shop windows. "
       "Keep the person, the jacket, its colour and its proportions exactly the same.",
    2: "Add a short headline in clean white type at the top: 「冬の新作」 and underneath, "
       "smaller, the price in yen. Keep everything else unchanged.",
}

_state: dict = {"image": None, "chat": None, "product": {}}
_ops: dict[str, types.GenerateVideosOperation] = {}
_videos: dict[str, tuple[bytes | None, str | None]] = {}


@functools.cache  # one client per process: a throwaway client can be closed mid-call
def _global():
    return genai.Client(vertexai=True, project=PROJECT, location="global")


@functools.cache  # one client per process: a throwaway client can be closed mid-call
def _us():
    return genai.Client(vertexai=True, project=PROJECT, location="us-central1")  # Veo region


def _cfg():
    return types.GenerateContentConfig(
        response_modalities=["TEXT", "IMAGE"], image_config=types.ImageConfig(aspect_ratio="16:9"))


def _first_image(resp) -> bytes:
    for part in resp.candidates[0].content.parts:
        if part.inline_data and part.inline_data.data:
            return part.inline_data.data
    raise RuntimeError("The model returned no image; try again.")


def hero_image(product: dict) -> tuple[bytes, str, float]:
    prompt = (f"Editorial fashion campaign photograph: a model wearing the {product.get('colour', '')} "
              f"{product.get('name', 'puffer jacket')} ({product.get('material', '')}), walking through a calm "
              "Scandinavian city street on a crisp winter morning. Quiet, minimal, premium. Natural light, muted "
              "palette, the garment clearly visible, space at the top for a headline. No text, no logos.")
    t = time.perf_counter()
    r = _global().models.generate_content(model=IMAGE_FAST, contents=prompt, config=_cfg())
    img = _first_image(r)
    _state.update(image=img, chat=None, product=product)
    return img, prompt, round(time.perf_counter() - t, 1)


def packshot(product: dict) -> tuple[bytes, float]:
    """A clean catalogue image for the storefront, generated from the product record."""
    prompt = (f"Studio e-commerce product photograph of a {product['colour']} {product['name']} "
              f"({product['category'].lower()}, {product['material']}). {product['description']} "
              "Shown on an invisible mannequin or neatly laid flat, centred on a warm off-white background, "
              "soft natural shadow, true-to-life colour and texture. No model, no text, no logos, no props.")
    t = time.perf_counter()
    r = _global().models.generate_content(
        model=IMAGE_FAST, contents=prompt,
        config=types.GenerateContentConfig(response_modalities=["TEXT", "IMAGE"],
                                           image_config=types.ImageConfig(aspect_ratio="4:5")))
    return _first_image(r), round(time.perf_counter() - t, 1)


def styled_look(products: list[dict], photos: list[tuple[bytes, str]], packshots: list[bytes]) -> tuple[bytes, str, float, str]:
    """See it styled: Nano Banana Pro puts the recommended piece(s) with the shopper's own outfit.

    With a shopper photo it edits that photo; without one it makes a quiet editorial image of the
    pieces styled together. Product packshots, when they exist, keep colour and cut true to the catalogue.
    """
    names = " and ".join(f"the {p['colour']} {p['name']} ({p['material']})" for p in products)
    if photos:
        mode = "with your photo"
        prompt = (f"The first image is a shopper's own photo. The images after it are YeYo catalogue shots. "
                  f"Show how {names} would look with what they are wearing. If a person is in the photo, keep the "
                  "same person, face, hair, build, pose and setting, and dress them in the YeYo piece in place of the "
                  "garment it would replace; keep the rest of their outfit. If the photo shows clothes alone, make a "
                  "neat flat lay of their pieces with the YeYo piece. Match the catalogue colour, fabric and cut exactly. "
                  "Soft natural light, calm and premium. No text, no logos.")
    else:
        mode = "editorial"
        prompt = (f"Quiet editorial fashion photograph of {names}, styled together on a model in a calm, warm, "
                  "minimal interior with soft daylight. Cream, stone and bronze tones. Match the catalogue colour, "
                  "fabric and cut exactly. No text, no logos.")
    parts: list = [types.Part.from_bytes(data=b, mime_type=m) for b, m in photos[:1]]
    parts += [types.Part.from_bytes(data=b, mime_type="image/png") for b in packshots[:2]]
    parts.append(prompt)
    t = time.perf_counter()
    r = _global().models.generate_content(
        model=IMAGE_PRO, contents=parts,
        config=types.GenerateContentConfig(response_modalities=["TEXT", "IMAGE"],
                                           image_config=types.ImageConfig(aspect_ratio="4:5")))
    return _first_image(r), prompt, round(time.perf_counter() - t, 1), mode


def edit_turn(turn: int) -> tuple[bytes, str, float]:
    if _state["image"] is None:
        raise RuntimeError("Create the hero image first.")
    if turn not in EDIT_TURNS:
        raise RuntimeError("Turn must be 1 or 2.")
    t = time.perf_counter()
    if turn == 1 or _state["chat"] is None:
        _state["chat"] = _global().chats.create(model=IMAGE_PRO, config=_cfg())
        msg = [types.Part.from_bytes(data=_state["image"], mime_type="image/png"), EDIT_TURNS[1]]
        if turn == 2:  # the page skipped turn 1; run it first so turn 2 has context
            _state["image"] = _first_image(_state["chat"].send_message(msg))
            msg = EDIT_TURNS[2]
    else:
        msg = EDIT_TURNS[2]
    img = _first_image(_state["chat"].send_message(msg))
    _state["image"] = img
    return img, EDIT_TURNS[turn], round(time.perf_counter() - t, 1)


def start_video() -> str:
    if _state["image"] is None:
        raise RuntimeError("Create an image first.")
    name = _state["product"].get("name", "jacket")
    op = _us().models.generate_videos(
        model=VIDEO,
        prompt=(f"Slow cinematic push-in on the {name}. Gentle rain, neon reflections, the model "
                "turns towards camera and smiles. Smooth, premium, 8 seconds."),
        image=types.Image(image_bytes=_state["image"], mime_type="image/png"),
        config=types.GenerateVideosConfig(aspect_ratio="16:9", duration_seconds=8,
                                          number_of_videos=1, generate_audio=True),
    )
    _ops[op.name] = op
    return op.name


def video_status(name: str) -> tuple[bool, bytes | None, str | None]:
    if name in _videos:
        v, uri = _videos[name]
        return True, v, uri
    op = _ops.get(name) or types.GenerateVideosOperation(name=name)
    op = _us().operations.get(op)
    _ops[name] = op
    if not op.done:
        return False, None, None
    if op.error:
        raise RuntimeError(f"Veo error: {op.error}")
    video = op.response.generated_videos[0].video
    _videos[name] = (video.video_bytes, video.uri)
    return True, video.video_bytes, video.uri
