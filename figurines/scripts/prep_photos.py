#!/usr/bin/env python3
"""Stage 1 - get client photos ready to attach in ChatGPT (local, no API).

  python3 scripts/prep_photos.py projects/$NAME/input -o projects/$NAME/photos_prepped
  python3 scripts/prep_photos.py projects/$NAME/input -o projects/$NAME/photos_prepped \\
      --crop mum=family.jpg:0.02,0.10,0.40,1.0 --crop dad=family.jpg:0.38,0.05,0.75,1.0

Each photo is EXIF-rotated, converted to RGB PNG and shrunk so its long side
is at most --max px (ChatGPT does not need more, and uploads stay small).

Group photos: --crop NAME=SOURCE:x0,y0,x1,y1 cuts one person out into
NAME.png (fractions of width/height if all four are <= 1, else pixels).  A
photo with crops is not also copied whole.  Look at the photo to choose the
boxes; keep the whole person and some margin.  Alternatively skip the crop
and describe the person in subjects.json ("subject": "the man on the right")
- chatgpt_prompts.py puts that in the prompt.

No background removal: the prompts ask ChatGPT for a plain white background.
HEIC needs `pip install pillow-heif`; otherwise convert to JPEG first.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image, ImageOps

from _util import list_images

try:  # optional HEIC support
    import pillow_heif  # type: ignore

    pillow_heif.register_heif_opener()
except ImportError:
    pass


def parse_crop(spec: str):
    name, _, rest = spec.partition("=")
    src, _, box = rest.rpartition(":")
    vals = [float(v) for v in box.split(",")]
    if not name or not src or len(vals) != 4:
        raise SystemExit(f"--crop {spec!r}: expected NAME=SOURCE:x0,y0,x1,y1")
    return name, src, vals


def load(p: Path) -> Image.Image:
    try:
        return ImageOps.exif_transpose(Image.open(p)).convert("RGB")
    except Exception as e:  # noqa: BLE001 - report which file and why
        hint = " (HEIC: pip install pillow-heif, or convert to JPEG)" if p.suffix.lower() == ".heic" else ""
        raise SystemExit(f"{p}: cannot open: {e}{hint}")


def shrink(im: Image.Image, longest: int) -> Image.Image:
    if max(im.size) > longest:
        im = im.copy()
        im.thumbnail((longest, longest), Image.LANCZOS)
    return im


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="photo or directory of photos")
    ap.add_argument("-o", "--output-dir", required=True)
    ap.add_argument("--crop", action="append", default=[], metavar="NAME=SOURCE:x0,y0,x1,y1")
    ap.add_argument("--max", type=int, default=2048, help="longest side in px (default 2048)")
    a = ap.parse_args(argv)

    out = Path(a.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    photos = list_images(a.input)
    crops = [parse_crop(c) for c in a.crop]
    cropped = set()
    for name, src, (x0, y0, x1, y1) in crops:
        match = [p for p in photos if p.name == src or p.stem == Path(src).stem]
        if not match:
            raise SystemExit(f"--crop {name}: no photo {src!r} in {a.input}")
        im = load(match[0])
        W, H = im.size
        if max(x0, y0, x1, y1) <= 1:
            x0, x1, y0, y1 = x0 * W, x1 * W, y0 * H, y1 * H
        box = tuple(int(round(v)) for v in (max(0, x0), max(0, y0), min(W, x1), min(H, y1)))
        if box[2] - box[0] < 32 or box[3] - box[1] < 32:
            raise SystemExit(f"--crop {name}: box {box} is empty or tiny")
        dst = out / f"{name}.png"
        shrink(im.crop(box), a.max).save(dst)
        cropped.add(match[0])
        print(f"{match[0].name} {box} -> {dst}")
    for p in photos:
        if p in cropped:
            continue
        dst = out / f"{p.stem}.png"
        im = shrink(load(p), a.max)
        im.save(dst)
        print(f"{p.name} -> {dst} ({im.size[0]}x{im.size[1]})")
    print(f"next: write {out / 'subjects.json'} if any photo needs notes (glasses, pet, who to render), then\n"
          f"  python3 scripts/chatgpt_prompts.py {out} -o {out.parent / 'renders'} -s pixar -v 2")
    return 0


if __name__ == "__main__":
    sys.exit(main())
