"""YeYo campaign assets from live product data: image, multi-turn edit, video.

Steps (run one at a time during the demo, or all at once to rehearse):
  image : Nano Banana 2 (gemini-3.1-flash-image) creates a lifestyle shot of a
          product, using the product's name and price straight from BigQuery.
  edit  : Nano Banana Pro (gemini-3-pro-image) edits it over several turns in
          one conversation: new setting, then localised headline text.
  video : Veo (veo-3.1-fast-generate-001) turns the final image into an
          8-second product video. Start it early; it takes a minute or two.
  fetch : collects a video started earlier with --no-wait.

Examples:
  python media/campaign.py --step image --product-id 1029
  python media/campaign.py --step edit
  python media/campaign.py --step video --no-wait     # prints an operation name
  python media/campaign.py --step fetch --operation projects/.../operations/...

Every image and video Google's models generate carries an invisible SynthID
watermark, so YeYo can show where its assets came from.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import time

from google import genai
from google.genai import types

PROJECT = os.environ.get("GOOGLE_CLOUD_PROJECT")
DATASET = os.environ.get("YEYO_DATASET", f"{PROJECT}.yeyo")
IMAGE_FAST = os.environ.get("YEYO_IMAGE_MODEL", "gemini-3.1-flash-image")   # Nano Banana 2
IMAGE_PRO = os.environ.get("YEYO_IMAGE_PRO_MODEL", "gemini-3-pro-image")    # Nano Banana Pro
VIDEO = os.environ.get("YEYO_VIDEO_MODEL", "veo-3.1-fast-generate-001")    # or veo-3.1-generate-001
OUT = pathlib.Path(__file__).parent / "out"
OUT.mkdir(exist_ok=True)

EDIT_TURNS = [
    "Move this scene to a quiet Tokyo side street at dusk, light snow falling, warm shop windows. "
    "Keep the person, the jacket, its colour and its proportions exactly the same.",
    "Add a short headline in clean white type at the top: 「冬の新作」 and underneath, "
    "smaller, the price in yen. Keep everything else unchanged.",
]


def product(product_id: int) -> dict:
    from google.cloud import bigquery

    rows = bigquery.Client(project=PROJECT).query(
        f"SELECT name, line, category, colour, material, price_gbp FROM `{DATASET}.products` "
        "WHERE product_id = @p",
        job_config=bigquery.QueryJobConfig(
            query_parameters=[bigquery.ScalarQueryParameter("p", "INT64", product_id)]
        ),
    ).result()
    rows = [dict(r) for r in rows]
    if not rows:
        raise SystemExit(f"No product {product_id} in {DATASET}.products")
    return rows[0]


def _save_image(response, name: str) -> pathlib.Path:
    for part in response.candidates[0].content.parts:
        if part.inline_data and part.inline_data.data:
            path = OUT / name
            path.write_bytes(part.inline_data.data)
            print(f"saved {path}")
            return path
        if part.text:
            print("model:", part.text.strip()[:200])
    raise SystemExit("No image returned; try again or simplify the prompt.")


def step_image(product_id: int) -> None:
    p = product(product_id)
    prompt = (
        f"Editorial fashion campaign photograph: a model wearing the {p['colour']} {p['name']} "
        f"({p['material']}), walking through a calm Scandinavian city street on a crisp winter morning. "
        "Quiet, minimal, premium. Natural light, muted palette, garment clearly visible, space at the top "
        "for a headline. No text, no logos."
    )
    print("prompt:", prompt)
    client = genai.Client(vertexai=True, project=PROJECT, location="global")
    t = time.time()
    r = client.models.generate_content(
        model=IMAGE_FAST,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_modalities=["TEXT", "IMAGE"],
            image_config=types.ImageConfig(aspect_ratio="16:9"),
        ),
    )
    _save_image(r, "01_hero_nano_banana_2.png")
    (OUT / "product.json").write_text(json.dumps(p, default=str))
    print(f"Nano Banana 2 took {time.time() - t:.1f}s")


def step_edit() -> None:
    src = OUT / "01_hero_nano_banana_2.png"
    if not src.exists():
        raise SystemExit("Run --step image first.")
    client = genai.Client(vertexai=True, project=PROJECT, location="global")
    chat = client.chats.create(
        model=IMAGE_PRO,
        config=types.GenerateContentConfig(
            response_modalities=["TEXT", "IMAGE"],
            image_config=types.ImageConfig(aspect_ratio="16:9"),
        ),
    )
    image = types.Part.from_bytes(data=src.read_bytes(), mime_type="image/png")
    for i, turn in enumerate(EDIT_TURNS, start=1):
        print(f"turn {i}: {turn}")
        message = [image, turn] if i == 1 else turn
        r = chat.send_message(message)
        _save_image(r, f"0{i + 1}_edit_turn_{i}_nano_banana_pro.png")


def _latest_image() -> pathlib.Path:
    imgs = sorted(OUT.glob("0*.png"))
    if not imgs:
        raise SystemExit("Run --step image first.")
    return imgs[-1]


def step_video(wait: bool) -> None:
    src = _latest_image()
    p = json.loads((OUT / "product.json").read_text()) if (OUT / "product.json").exists() else {}
    client = genai.Client(vertexai=True, project=PROJECT, location="us-central1")  # Veo region
    op = client.models.generate_videos(
        model=VIDEO,
        prompt=(
            f"Slow cinematic push-in on the {p.get('name', 'jacket')}. Gentle rain, neon "
            "reflections, the model turns towards camera and smiles. Smooth, premium, 8 seconds."
        ),
        image=types.Image(image_bytes=src.read_bytes(), mime_type="image/png"),
        config=types.GenerateVideosConfig(
            aspect_ratio="16:9",
            duration_seconds=8,
            number_of_videos=1,
            generate_audio=True,
            output_gcs_uri=os.environ.get("YEYO_VIDEO_GCS_URI") or None,
        ),
    )
    print("operation:", op.name)
    if wait:
        _collect(client, op)


def _collect(client, op) -> None:
    t = time.time()
    while not op.done:
        time.sleep(10)
        op = client.operations.get(op)
        print(f"  waiting for Veo... {time.time() - t:.0f}s")
    if op.error:
        raise SystemExit(f"Veo error: {op.error}")
    video = op.response.generated_videos[0].video
    if video.video_bytes:
        path = OUT / "04_product_video_veo.mp4"
        path.write_bytes(video.video_bytes)
        print(f"saved {path}")
    else:
        print("video written to", video.uri)


def step_fetch(operation: str) -> None:
    client = genai.Client(vertexai=True, project=PROJECT, location="us-central1")
    _collect(client, types.GenerateVideosOperation(name=operation))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--step", choices=["image", "edit", "video", "fetch", "all"], default="all")
    ap.add_argument("--product-id", type=int, default=1029)
    ap.add_argument("--no-wait", action="store_true", help="start Veo and return straight away")
    ap.add_argument("--operation", help="operation name printed by --step video --no-wait")
    a = ap.parse_args()
    if a.step in ("image", "all"):
        step_image(a.product_id)
    if a.step in ("edit", "all"):
        step_edit()
    if a.step in ("video", "all"):
        step_video(wait=not a.no_wait)
    if a.step == "fetch":
        if not a.operation:
            raise SystemExit("--operation is required with --step fetch")
        step_fetch(a.operation)
