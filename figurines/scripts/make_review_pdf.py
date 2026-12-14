#!/usr/bin/env python3
"""Stage 2 - the client review PDF (local, Pillow only).

Before/after layout: each subject's prepped photo ("Before", photos_prepped/)
next to its render options.  `_vN` variants are detected automatically and shown as
Option 1, Option 2, ...  Originals from --source-dir go on the title page.
Build it from renders_FIXED, not renders.

  python3 scripts/make_review_pdf.py projects/$NAME/photos_prepped projects/$NAME/renders_fixed \\
    -o projects/$NAME/review.pdf --source-dir projects/$NAME/input \\
    --title "Pixar-Style Figurine Render - Review"
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from _util import list_images

PAGE = (1754, 1240)  # A4 landscape at 150 dpi
M = 70


def font(size, bold=False):
    names = ["DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf", "Arial.ttf"]
    for n in names:
        try:
            return ImageFont.truetype(n, size)
        except OSError:
            pass
    return ImageFont.load_default()


def fit(im: Image.Image, box) -> Image.Image:
    im = ImageOps.exif_transpose(im).convert("RGB")
    return ImageOps.contain(im, box, Image.LANCZOS)  # scale up or down to fill the cell


def base_name(stem: str) -> str:
    return re.sub(r"_v\d+$", "", stem)


def variant_no(stem: str) -> int:
    m = re.search(r"_v(\d+)$", stem)
    return int(m.group(1)) if m else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("before_dir", help="photos_prepped/ (the 'before' column)")
    ap.add_argument("renders_dir", help="renders_fixed/ (what ships)")
    ap.add_argument("-o", "--output", required=True)
    ap.add_argument("--source-dir", help="original photos for the title page")
    ap.add_argument("--title", default="Figurine Render - Review")
    a = ap.parse_args(argv)

    if Path(a.renders_dir).name == "renders":
        print("WARNING: building from renders/, not renders_fixed/ - the client should see the proportion-fixed set")
    befores = {p.stem: p for p in list_images(a.before_dir)}
    groups: dict[str, list[Path]] = defaultdict(list)
    for p in list_images(a.renders_dir):
        groups[base_name(p.stem)].append(p)
    pages = []

    # title page
    pg = Image.new("RGB", PAGE, "white")
    d = ImageDraw.Draw(pg)
    d.text((M, M), a.title, fill=(20, 20, 20), font=font(54, True))
    d.text((M, M + 80), f"{sum(len(v) for v in groups.values())} render option(s) for {len(groups)} figure(s). "
           "Please reply with the option you would like us to take forward.", fill=(80, 80, 80), font=font(26))
    if a.source_dir:
        srcs = list_images(a.source_dir)
        n = len(srcs)
        cell_w = (PAGE[0] - 2 * M - (n - 1) * 30) // max(n, 1)
        box = (min(cell_w, 700), PAGE[1] - 2 * M - 220)
        x = M
        for s in srcs:
            im = fit(Image.open(s), box)
            pg.paste(im, (x, M + 170))
            d.text((x, M + 180 + im.height), s.name, fill=(110, 110, 110), font=font(20))
            x += im.width + 30
    pages.append(pg)

    # one page per figure: before + options
    for name in sorted(groups):
        renders = sorted(groups[name], key=lambda p: variant_no(p.stem))
        cols = 1 + len(renders)
        cell = (PAGE[0] - 2 * M - (cols - 1) * 30) // cols
        box = (cell, PAGE[1] - 2 * M - 140)
        pg = Image.new("RGB", PAGE, "white")
        d = ImageDraw.Draw(pg)
        d.text((M, M - 20), name, fill=(20, 20, 20), font=font(40, True))
        x = M
        before = befores.get(name)
        items = [("Before", before)] + [(f"Option {i}", r) for i, r in enumerate(renders, 1)]
        for label, path in items:
            d.text((x, M + 50), label, fill=(60, 60, 60), font=font(30, True))
            if path is not None:
                im = fit(Image.open(path), box)
                pg.paste(im, (x, M + 100))
                d.text((x, M + 110 + im.height), path.name, fill=(140, 140, 140), font=font(18))
            else:
                d.text((x, M + 110), "(no before image)", fill=(160, 160, 160), font=font(22))
            x += cell + 30
        pages.append(pg)

    out = Path(a.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    pages[0].save(out, save_all=True, append_images=pages[1:], resolution=150)
    print(f"wrote {out}: {len(pages)} page(s), {len(groups)} figure(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
