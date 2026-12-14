#!/usr/bin/env python3
"""Palette helper for Stage 4 (WORKFLOW.md 5.1).  Local, free.

Seed a palette with k-means over the approved render (white background
dropped), then CLEAN IT UP BY EYE - raw cluster means come back shading-averaged
and muddy and make poor filament choices.  And preflight any palette: sorted by
Lab L, a gap of more than ~30 L between black and the next colour predicts
shadow bleed into black (plan on --black-chroma 8).

  python3 scripts/palette_check.py --image projects/$NAME/approved/me.png -n 5
  python3 scripts/palette_check.py --palette "#1B3C9E,#B81E1E,#D9A128,#E8B98F,#14100E"
"""

from __future__ import annotations

import argparse
import sys

import numpy as np
from PIL import Image

from _color import kmeans_palette, lightness_gap_report, parse_palette, srgb_to_lab, to_hex


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--image", help="render to seed from (white background is dropped)")
    ap.add_argument("-n", "--n-colors", type=int, default=5)
    ap.add_argument("--palette", help="palette to preflight")
    ap.add_argument("--gap", type=float, default=30.0, help="Lab-L gap that predicts bleed")
    a = ap.parse_args(argv)
    if not a.image and not a.palette:
        ap.error("give --image and/or --palette")

    if a.image:
        rgb = np.asarray(Image.open(a.image).convert("RGB")).reshape(-1, 3)
        lab = srgb_to_lab(rgb)
        fg = rgb[~((lab[:, 0] > 92) & (np.hypot(lab[:, 1], lab[:, 2]) < 6))]  # drop near-white bg
        pal = kmeans_palette(fg, a.n_colors)
        print(f"k-means seed ({len(fg):,} foreground pixels): \"{','.join(to_hex(c) for c in pal)}\"")
        print("  -> clean these up by eye into saturated, filament-like colours before use")
        if not a.palette:
            lines, _ = lightness_gap_report(pal, a.gap)
            print("\n".join(lines))
    if a.palette:
        pal = parse_palette(a.palette)
        print("palette sorted by Lab L (C = chroma):")
        lines, gap = lightness_gap_report(pal, a.gap)
        print("\n".join(lines))
        if gap <= a.gap:
            print(f"  OK: gap above the darkest colour is {gap:.1f} L (<= {a.gap:.0f})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
