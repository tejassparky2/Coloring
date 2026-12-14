#!/usr/bin/env python3
"""Block colouring: one flat colour per GEOMETRIC PART (WORKFLOW.md 5.3).

Same inputs as colorize_3mf.py (Stage 4.2 output), plus ONE Tripo
segmentation (tripo_segment through the Tripo MCP, ~40 credits, ~50 s; the
download is kept in seg_cache/ so re-runs with other palettes are free).
First run: exports the upload GLB, prints the MCP step, exits 3 (see
_tripo_mcp.py); run it through the MCP, then re-run the same command.
The segmentation is used only as a face LABEL MAP on the original watertight
mesh, which is never modified - so there is nothing to close and NO
tripo_mesh_complete step here (that belongs to Stage 6).

Hybrid (usually what you want): parts >= --mixed-frac homogeneous are
flattened to their majority colour; inside the rest, per-vertex snap with the
usual knobs.  --mixed-frac 0 = strict block (every part flat).

  python3 scripts/segment_paint_3mf.py models/me_textured.glb \\
    --geometry models/me_geometry.3mf -o models/seg/me_blockcolor.3mf \\
    --palette "#2C8B85,#DDA070,#1A1A1A,#F0EFEA" --height 150 \\
    --granularity detailed --mixed-frac 0.95 --black-chroma 8 \\
    --color-space lab --luma-weight 0.35 --obj

LIMIT - say it in the handoff: strict block drops every feature with no
geometry of its own (hair fused into the cranium, brows, logos, flag text).
Hybrid keeps them via the per-vertex fallback.

Try the free knob first: colorize_3mf.py --black-chroma 8 measured within
0.1-0.3 points of the 40-credit hybrid on the same model (EXP-022).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from _color import parse_hex, parse_palette, snap, to_hex
from _render import distinct_colors
from _segment import label_source_faces, load_parts, make_transform, match_error, segment, z_range
from _threemf import write_color_3mf
from _tripo_mcp import NeedsTripo, clear_todo, handoff
from colorize_3mf import add_common_color_args, distribution_lines, fuse, log, vote_faces, write_outputs


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("glb", help="<n>_textured.glb")
    ap.add_argument("--geometry", required=True, help="<n>_geometry.3mf")
    ap.add_argument("-o", "--output", required=True)
    ap.add_argument("--palette", required=True)
    ap.add_argument("--height", type=float, required=True)
    ap.add_argument("--granularity", choices=["simple", "balanced", "detailed"], default="detailed")
    ap.add_argument("--mixed-frac", type=float, default=0.70,
                    help="flatten parts at least this homogeneous (0 = strict block, 0.95 = hybrid)")
    ap.add_argument("--part", action="append", metavar="IDX=#HEX", help="force a part's colour (runs last)")
    ap.add_argument("--parts-map", help="also write a 3MF with one distinct colour per part")
    ap.add_argument("--cache", help="segmentation cache dir (default <output dir>/seg_cache)")
    add_common_color_args(ap)
    a = ap.parse_args(argv)

    out = Path(a.output)
    cache = Path(a.cache) if a.cache else out.parent / "seg_cache"
    V, F, vcol, _ = fuse(a.glb, a.geometry, a.height, a.up_axis, a.geometry_up_axis)
    palette = parse_palette(a.palette)
    if a.color_space == "rgb":
        log("NOTE: RGB snap - grey hair is nearer teal than white in RGB; consider --color-space lab --luma-weight 0.35")
    snap_kw = dict(space=a.color_space, luma_weight=a.luma_weight, dark_below=None, black_chroma=a.black_chroma)
    pv = vote_faces(F, snap(vcol, palette, **snap_kw), vcol, palette, snap_kw)  # the per-vertex answer

    tag = Path(a.glb).stem.replace("_textured", "")
    try:
        seg = segment(V, F, cache, a.granularity, tag)
    except NeedsTripo as n:
        return handoff([n], cache / tag)
    clear_todo(cache / tag)
    parts = load_parts(seg.model)
    fn, rep = make_transform(parts, V, seg.task)
    parts_mm = [(n, fn(PV), PF) for n, PV, PF in parts]
    log(rep)
    mean, mx, exact = match_error(parts_mm, V)
    log(f"match error: mean {mean:.3f} mm, max {mx:.3f} mm ({100 * exact:.2f}% of part vertices within 0.0001 mm)")
    labels, unclaimed = label_source_faces(V, F, parts_mm, tol=max(1e-3, 1e-5 * a.height))
    log(f"{100 * unclaimed:.2f}% unclaimed -> nearest neighbour")
    if unclaimed > 0.01:
        log("WARNING: more than 1% of faces unclaimed - the part->mm map is wrong. With 100% unclaimed the "
            "output silently equals the per-vertex result. Stop and fix the alignment.")

    area = 0.5 * np.linalg.norm(np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]), axis=1)
    res = pv.copy()
    K = len(palette)
    log(f"{len(parts)} parts (granularity {a.granularity}, mixed-frac {a.mixed_frac}):")
    log("  idx   faces      z-range (mm)      majority   homog  decision")
    for i, (name, _, _) in enumerate(parts_mm):
        sel = labels == i
        if not sel.any():
            log(f"  {i:>3}  {0:>8,}  (claims no faces)")
            continue
        w = np.bincount(pv[sel], weights=area[sel], minlength=K)
        maj = int(w.argmax())
        homog = w[maj] / w.sum()
        flat = homog >= a.mixed_frac
        if flat:
            res[sel] = maj
        zlo, zhi = z_range(V[F[sel].ravel()])
        log(f"  {i:>3}  {sel.sum():>8,}  {zlo:7.1f}-{zhi:7.1f}  {to_hex(palette[maj])}  {homog:5.2f}  "
            f"{'flat' if flat else 'per-vertex'}   ({name})")

    for spec in a.part or []:
        idx, _, hx = spec.partition("=")
        rgb = parse_hex(hx)
        hit = np.nonzero(np.all(palette == rgb, axis=1))[0]
        if len(hit):
            slot = int(hit[0])
        else:
            palette = np.vstack([palette, rgb])
            slot = len(palette) - 1
            log(f"--part {spec}: {to_hex(rgb)} not in palette - APPENDED as slot {slot + 1} "
                f"(now {len(palette)} filaments)")
        res[labels == int(idx)] = slot

    diff = (res != pv).mean()
    log(f"{100 * diff:.1f}% of faces differ from the per-vertex result")
    if diff == 0:
        log("WARNING: 0.0% differ - check the unclaimed % above; the part map may have degenerated.")

    if a.parts_map:
        cols = distinct_colors(len(parts_mm))
        write_color_3mf(a.parts_map, V, F, labels, cols, name=Path(a.parts_map).stem,
                        application="figurines/segment_paint_3mf.py parts map")
        log(f"wrote parts map {a.parts_map}: part i = colour i; render it with render_3mf.py, then --part IDX=#HEX")
        for i in range(len(parts_mm)):
            log(f"  part {i}: {to_hex(cols[i])}")

    log("face distribution:")
    for ln in distribution_lines(res, palette):
        log(ln)
    log(f"filaments: {len(palette)}  \"{','.join(to_hex(c) for c in palette)}\"")
    write_outputs(out, V, F, res, palette, a.encoding, a.obj, out.stem)
    return 0


if __name__ == "__main__":
    sys.exit(main())
