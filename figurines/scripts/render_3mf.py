#!/usr/bin/env python3
"""Render a coloured 3MF the way the slicer will show it.  THE colour
verification tool (WORKFLOW.md section 6).

Reads the shipped FILE - not in-memory arrays - and follows its <build> graph
like a slicer: build items -> components -> meshes.  Colour comes from the
file's own per-triangle p1 against its own <m:colorgroup> (or basematerials),
or from Bambu `paint_color` codes against Metadata/project_settings.config.
Rendered from several angles with an exact z-buffer.

A file with an empty <build> renders as an empty plate and exits non-zero:
that is what Bambu would show.

  python3 scripts/render_3mf.py models/me_colored.3mf -o models/me_views.png
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from _color import to_hex
from _render import render_views
from _threemf import Package, flatten


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", help="3MF to render")
    ap.add_argument("-o", "--output", help="PNG (default <file>_views.png)")
    ap.add_argument("--angles", default="0,45,135,180,270", help="degrees about Z; 0 = front")
    ap.add_argument("--width", type=int, default=460, help="pixels per view")
    ap.add_argument("--height", type=int, default=600, help="pixels per view")
    ap.add_argument("--ssaa", type=int, default=2, help="supersampling factor")
    a = ap.parse_args(argv)

    path = Path(a.file)
    out = Path(a.output) if a.output else path.with_name(path.stem + "_views.png")
    pkg = Package(path)
    inst = flatten(pkg)
    angles = [float(x) for x in a.angles.split(",") if x.strip()]

    if not inst:
        print(f"{path.name}: NOTHING ON THE PLATE - <build> places no geometry. "
              "Bambu will open this blank. (WORKFLOW.md 6.2)")
        im = render_views(np.zeros((0, 3)), np.zeros((0, 3), int), np.zeros((0, 3)), angles, a.width, a.height,
                          a.ssaa, title=f"{path.name}: EMPTY BUILD - slicer shows a blank plate")
        im.save(out)
        print(f"wrote {out}")
        return 2

    Vs, Fs, cols, off = [], [], [], 0
    totals: dict[str, int] = {}
    kinds = set()
    for it in inst:
        Vs.append(it.V)
        Fs.append(it.F + off)
        off += len(it.V)
        slot = np.clip(it.slot, 0, len(it.palette) - 1)
        cols.append(it.palette[slot])
        kinds.add(it.kind)
        for k, c in zip(*np.unique(slot, return_counts=True)):
            key = to_hex(it.palette[k])
            totals[key] = totals.get(key, 0) + int(c)
    V, F, C = np.concatenate(Vs), np.concatenate(Fs), np.concatenate(cols)
    n = len(F)
    ext = V.max(0) - V.min(0)
    print(f"{path.name}: {len(inst)} mesh instance(s), {n:,} faces, "
          f"{ext[0]:.1f} x {ext[1]:.1f} x {ext[2]:.1f} mm, colour source: {', '.join(sorted(kinds))}")
    if "basematerials" in kinds:
        print("NOTE: basematerials colours are drawn here, but Bambu Studio shows NO colour for them.")
    legend = []
    print("face distribution:")
    for hx, c in sorted(totals.items(), key=lambda kv: -kv[1]):
        print(f"  {hx}: {c:>9,} faces  {100 * c / n:5.1f}%")
        legend.append((hx, f"{hx}  {100 * c / n:.1f}%"))
    title = f"{path.name}  -  {n:,} faces, {ext[2]:.1f} mm tall, {len(totals)} colour(s)"
    im = render_views(V, F, C, angles, a.width, a.height, a.ssaa, title=title, legend=legend)
    im.save(out)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
