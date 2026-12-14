"""fal.ai helpers (fal-client 1.x).  Reads FAL_KEY from the environment and
raises KeyError if it is unset, so a missing key fails before any work."""

from __future__ import annotations

import os
from pathlib import Path

import requests

os.environ["FAL_KEY"]  # noqa: B018 - fail fast (KeyError) when the key is missing

import fal_client  # noqa: E402

# endpoint ids (checked against fal.ai's OpenAPI schemas, 2026-12)
GPT_IMAGE_EDIT = "openai/gpt-image-2/edit"  # prompt, image_urls[], quality, output_format -> images[0].url
BIREFNET = "fal-ai/birefnet/v2"  # image_url, model, operating_resolution, output_format -> image.url
MOONDREAM_DETECT = "fal-ai/moondream2/object-detection"  # image_url, object -> objects[] (x_min.. 0-1)
MOONDREAM_QUERY = "fal-ai/moondream2/visual-query"  # image_url, prompt -> output (str)


def upload(path) -> str:
    return fal_client.upload_file(str(path))


def run(endpoint: str, arguments: dict) -> dict:
    return fal_client.subscribe(endpoint, arguments=arguments, with_logs=False)


def download(url: str, dest) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    r = requests.get(url, timeout=300)
    r.raise_for_status()
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(r.content)
    tmp.replace(dest)
    return dest
