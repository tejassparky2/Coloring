#!/usr/bin/env python3
"""Stage 1 - remove the background (BiRefNet v2 on fal.ai).

Output: subject composited on WHITE, cropped to the subject, padded to SQUARE.
Square matters - the image model and the review PDF both assume it.

  python3 scripts/remove_bg.py projects/$NAME/input -o projects/$NAME/nobg
  #   ...or projects/$NAME/extracted as input, for group jobs

Idempotent: existing outputs are skipped.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from _util import add_batch_args, list_images, run_batch


def white_square(rgba: Image.Image, margin: float = 0.06) -> Image.Image:
    rgba = rgba.convert("RGBA")
    a = np.asarray(rgba)[:, :, 3]
    ys, xs = np.nonzero(a > 10)
    if len(xs) == 0:
        raise ValueError("no foreground found")
    crop = rgba.crop((xs.min(), ys.min(), xs.max() + 1, ys.max() + 1))
    side = int(max(crop.size) * (1 + 2 * margin))
    canvas = Image.new("RGBA", (side, side), (255, 255, 255, 255))
    canvas.alpha_composite(crop, ((side - crop.width) // 2, (side - crop.height) // 2))
    return canvas.convert("RGB")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="image or directory")
    ap.add_argument("-o", "--output-dir", required=True)
    ap.add_argument("--model", default="General Use (Heavy)",
                    help="BiRefNet model: 'General Use (Light)', 'General Use (Heavy)', 'Portrait', 'Matting', ...")
    add_batch_args(ap)
    a = ap.parse_args(argv)

    import _fal

    out = Path(a.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    def one(img: Path):
        dest = out / f"{img.stem}.png"
        if dest.exists():
            print(f"skip {dest.name} (exists)")
            return
        # normalise EXIF rotation before upload (phone photos)
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / f"{img.stem}.png"
            ImageOps.exif_transpose(Image.open(img)).convert("RGB").save(src)
            res = _fal.run(_fal.BIREFNET, {"image_url": _fal.upload(src), "model": a.model,
                                           "output_format": "png", "refine_foreground": True})
            cut = _fal.download(res["image"]["url"], Path(td) / "cut.png")
            white_square(Image.open(cut)).save(dest)
        print(f"wrote {dest}", flush=True)

    imgs = list_images(a.input, a.limit)
    fails = run_batch(one, imgs, a.workers, lambda p: p.name)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
