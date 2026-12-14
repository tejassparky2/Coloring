#!/usr/bin/env python3
"""Stage 1 (group photos only) - detect and crop each person with Moondream2
object detection on fal.ai.

  python3 scripts/extract_people.py projects/$NAME/input -o projects/$NAME/extracted

Crops are written left-to-right as <stem>_person_<i>.png (or --name BASE).
Skip this step if you already have one photo per person.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image, ImageOps

from _util import add_batch_args, list_images, run_batch


def boxes_px(objects, W, H):
    """Moondream returns x_min/y_min/x_max/y_max, normalised 0-1 (pixels are
    accepted too, in case the endpoint ever changes)."""
    out = []
    for o in objects or []:
        b = o.get("bbox", o) if isinstance(o, dict) else o
        try:
            x0, y0, x1, y1 = (float(b[k]) for k in ("x_min", "y_min", "x_max", "y_max"))
        except (KeyError, TypeError):
            continue
        if max(x0, y0, x1, y1) <= 1.5:
            x0, x1, y0, y1 = x0 * W, x1 * W, y0 * H, y1 * H
        out.append((x0, y0, x1, y1))
    return sorted(out, key=lambda b: (b[0] + b[2]) / 2)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="image or directory")
    ap.add_argument("-o", "--output-dir", required=True)
    ap.add_argument("--padding", type=float, default=0.05, help="padding fraction around each crop")
    ap.add_argument("--object", default="person", help="what to detect: person, dog, ...")
    ap.add_argument("--name", help="base name for crops (default <stem>_<object>_<i>)")
    add_batch_args(ap)
    a = ap.parse_args(argv)

    import _fal

    out = Path(a.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    def one(img: Path):
        im = ImageOps.exif_transpose(Image.open(img)).convert("RGB")
        base = a.name or f"{img.stem}_{a.object}"
        if any(out.glob(f"{base}_*.png")):
            print(f"skip {img.name} ({base}_*.png exist)")
            return
        tmp = out / f".{img.stem}_upload.png"
        im.save(tmp)
        try:
            res = _fal.run(_fal.MOONDREAM_DETECT, {"image_url": _fal.upload(tmp), "object": a.object})
        finally:
            tmp.unlink(missing_ok=True)
        boxes = boxes_px(res.get("objects"), im.width, im.height)
        if not boxes:
            print(f"{img.name}: no '{a.object}' detected")
            return
        for i, (x0, y0, x1, y1) in enumerate(boxes, 1):
            px, py = (x1 - x0) * a.padding, (y1 - y0) * a.padding
            crop = im.crop((max(0, int(x0 - px)), max(0, int(y0 - py)),
                            min(im.width, int(x1 + px)), min(im.height, int(y1 + py))))
            dest = out / f"{base}_{i}.png"
            crop.save(dest)
            print(f"wrote {dest} ({crop.width}x{crop.height})", flush=True)

    fails = run_batch(one, list_images(a.input, a.limit), a.workers, lambda p: p.name)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
