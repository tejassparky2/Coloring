#!/usr/bin/env python3
"""Fuse Tripo's textured GLB (colour) with its watertight 3MF (geometry) into
an N-filament colour 3MF.  Per-VERTEX colour decision.  WORKFLOW.md 5.2.

  1. sample the GLB texture -> per-vertex RGB
  2. reorient to Z-up, scale Z to --height, centre X/Y, floor at Z=0
  3. same normalisation for the --geometry mesh
  4. KDTree nearest-vertex colour transfer GLB -> geometry (should be ~0 mm)
  5. snap each vertex to the nearest palette colour (knobs below)
  6. face colour = majority vote of its three vertices
  7. optional morphological opening (--open), floor band (--floor-color)
  8. write <m:colorgroup> per-triangle p1 3MF (+ OBJ/MTL with --obj)

Example:
  python3 scripts/colorize_3mf.py models/me_textured.glb \\
    --geometry models/me_geometry.3mf -o models/me_colored.3mf \\
    --palette "#1B3C9E,#B81E1E,#D9A128,#E8B98F,#14100E" --height 120 --obj \\
    --black-chroma 8 --color-space lab --luma-weight 0.35
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from _color import (
    kmeans_palette,
    lightness_gap_report,
    parse_hex,
    parse_palette,
    snap,
    to_hex,
)
from _mesh import (
    align_to_reference,
    default_up_for,
    face_adjacency,
    fmt_extents,
    load_colored,
    load_geometry,
    mesh_report,
    orient_and_normalise,
    UP_ROTATIONS,
    normalise,
)
from _threemf import write_color_3mf, write_obj


def log(*a):
    print(*a, flush=True)


# --------------------------------------------------------------------------
# stages, importable by segment_paint_3mf.py
# --------------------------------------------------------------------------


def fuse(glb, geometry, height, up_axis="auto", geometry_up_axis="auto"):
    """Steps 1-4.  Returns V, F (normalised geometry), vertex RGB, info dict."""
    t = time.time()
    Vg, Fg, Cg = load_colored(glb)
    up = default_up_for(glb) if up_axis == "auto" else up_axis
    Vg, _ = orient_and_normalise(Vg, up, height)
    log(f"colour source: {Path(glb).name}  {len(Vg):,} vertices, {len(Fg):,} faces (up={up})")

    if geometry is None:
        V, F = Vg, Fg
        dist = np.zeros(len(V))
        log("no --geometry: writing the GLB's own mesh (NOT watertight - Tripo raw mesh)")
    else:
        V0, F = load_geometry(geometry)
        if geometry_up_axis == "auto":
            V, _R, score, rep = align_to_reference(V0, Vg, height, preferred=default_up_for(geometry))
            log(rep)
        else:
            V, _ = normalise(V0 @ UP_ROTATIONS[geometry_up_axis].T, height)
        log(f"geometry: {Path(geometry).name}  {len(V):,} vertices, {len(F):,} faces")
        dist, idx = cKDTree(Vg).query(V)
        Cg = Cg[idx]
    log(f"colour transfer distance: mean {dist.mean():.3f} mm, max {dist.max():.3f} mm"
        f"  ({time.time() - t:.1f}s)")
    if dist.mean() > 0.01 * height:
        log("WARNING: GLB and geometry do not share a frame (mean transfer distance > 1% of height).\n"
            "         Did both come from the SAME Tripo task? (WORKFLOW.md 4.2)")
    return V, F, Cg, {"transfer_mean": float(dist.mean()), "transfer_max": float(dist.max())}


def vote_faces(F, vslot, vcol, palette, snap_kw):
    """Majority of the three vertex slots; 3-way ties snap the face's mean colour."""
    a, b, c = vslot[F[:, 0]], vslot[F[:, 1]], vslot[F[:, 2]]
    fs = np.where((a == b) | (a == c), a, np.where(b == c, b, -1)).astype(np.int64)
    tie = np.nonzero(fs < 0)[0]
    if len(tie):
        mean = vcol[F[tie]].astype(np.float64).mean(1)
        fs[tie] = snap(mean, palette, **snap_kw)
    return fs


def morph_open(fslot, slot, radius, adj, n_faces):
    """Morphological opening of one colour region on the face graph: erode
    `radius`, dilate `radius` back inside the original region.  Bands thinner
    than 2*radius faces vanish; thick regions keep their exact boundary.
    Removed faces take the majority colour of their (non-`slot`) neighbours."""
    orig = fslot == slot
    cur = orig.copy()
    a, b = adj[:, 0], adj[:, 1]
    for _ in range(radius):  # erode
        edge = np.zeros(n_faces, dtype=bool)
        edge[a[cur[a] & ~cur[b]]] = True
        edge[b[cur[b] & ~cur[a]]] = True
        cur &= ~edge
    for _ in range(radius):  # dilate, constrained to the original region
        grow = np.zeros(n_faces, dtype=bool)
        grow[b[cur[a] & ~cur[b]]] = True
        grow[a[cur[b] & ~cur[a]]] = True
        cur |= grow & orig
    removed = orig & ~cur
    out = fslot.copy()
    out[removed] = -1
    K = int(fslot.max()) + 1
    pending = removed.copy()
    for _ in range(10_000):
        if not pending.any():
            break
        votes = np.zeros((n_faces, K), dtype=np.int32)
        for p, q in ((a, b), (b, a)):
            m = pending[p] & (out[q] >= 0) & (out[q] != slot)
            np.add.at(votes, (p[m], out[q][m]), 1)
        got = pending & (votes.sum(1) > 0)
        if not got.any():
            break
        out[got] = votes[got].argmax(1)
        pending &= ~got
    out[pending] = slot  # islands with no other neighbour keep their colour
    return out, int(removed.sum())


def region_count(fslot, slot, adj, n_faces):
    """Connected components of one colour (for before/after reporting)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    m = (fslot[adj[:, 0]] == slot) & (fslot[adj[:, 1]] == slot)
    e = adj[m]
    G = coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(n_faces, n_faces))
    _, lab = connected_components(G, directed=False)
    sel = fslot == slot
    if not sel.any():
        return 0, 0
    _, sizes = np.unique(lab[sel], return_counts=True)
    return len(sizes), int((sizes < 50).sum())


def distribution_lines(fslot, palette, names=None):
    n = len(fslot)
    counts = np.bincount(fslot, minlength=len(palette))
    lines = []
    for k, c in enumerate(palette):
        tag = f" {names[k]}" if names else ""
        lines.append(f"  {k + 1}. {to_hex(c)}{tag}: {counts[k]:>9,} faces  {100 * counts[k] / max(n, 1):5.1f}%")
    unused = [to_hex(palette[k]) for k in range(len(palette)) if counts[k] == 0]
    if unused:
        lines.append(f"  WARNING: unused palette colours {unused} - they still occupy filament slots")
    return lines


def write_outputs(out, V, F, fslot, palette, encoding, obj, name):
    out = Path(out)
    write_color_3mf(out, V, F, fslot, palette, encoding=encoding, name=name)
    log(f"wrote {out}")
    if obj:
        write_obj(out.with_suffix(".obj"), V, F, fslot, palette)
        log(f"wrote {out.with_suffix('.obj')} (+ .mtl)")


def parse_open(specs, palette):
    """['#F0E9DC=6', ...] -> [(slot, radius)], appending nothing."""
    out = []
    for s in specs or []:
        hx, _, r = s.partition("=")
        rgb = parse_hex(hx)
        hits = np.nonzero(np.all(palette == rgb, axis=1))[0]
        if not len(hits):
            raise SystemExit(f"--open {s}: {hx} is not in the palette ({[to_hex(p) for p in palette]})")
        out.append((int(hits[0]), int(r or 6)))
    return out


def add_common_color_args(ap):
    ap.add_argument("--color-space", choices=["rgb", "lab"], default="rgb")
    ap.add_argument("--luma-weight", type=float, default=1.0,
                    help="Lab only: weight on L (0.35 = hue/chroma decide)")
    ap.add_argument("--black-chroma", type=float, default=0.0,
                    help="darkest slot only takes vertices with Lab chroma below this (8 on humans)")
    ap.add_argument("--encoding", choices=["colorgroup", "basematerials"], default="colorgroup",
                    help="colorgroup is what Bambu reads; basematerials shows NO colour in Bambu")
    ap.add_argument("--obj", action="store_true", help="also write OBJ+MTL (crispest Bambu import)")
    ap.add_argument("--up-axis", choices=["auto", "x", "y", "z"], default="auto",
                    help="colour source up axis (auto: glTF=y)")
    ap.add_argument("--geometry-up-axis", choices=["auto", "x", "y", "z"], default="auto",
                    help="geometry up axis (auto: aligned to the colour source)")


# --------------------------------------------------------------------------


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("glb", help="<n>_textured.glb (colour source)")
    ap.add_argument("--geometry", help="<n>_geometry.3mf (watertight, same Tripo task)")
    ap.add_argument("-o", "--output", required=True)
    ap.add_argument("--palette", help="comma-separated hex filament colours")
    ap.add_argument("-n", "--n-colors", type=int, default=5, help="k-means colours when no --palette")
    ap.add_argument("--height", type=float, default=120.0, help="target Z height, mm")
    ap.add_argument("--fit-sample", type=int, default=40000, help="k-means sample size")
    ap.add_argument("--dark-below", type=float, default=None,
                    help="hard floor: Lab L below this -> darkest colour (use with --color-space lab)")
    ap.add_argument("--open", action="append", metavar="#HEX=N",
                    help="morphological opening of one colour, radius N faces (repeatable)")
    ap.add_argument("--floor-color", help="force the bottom band to this colour")
    ap.add_argument("--floor-frac", type=float, default=0.05, help="bottom band height fraction")
    ap.add_argument("--preview", metavar="PNG", nargs="?", const="",
                    help="quick render of the in-memory result (NOT the shipped file - verify with render_3mf.py)")
    add_common_color_args(ap)
    args = ap.parse_args(argv)

    if args.dark_below is not None and args.color_space != "lab":
        log("WARNING: --dark-below snaps the leftovers in RGB, where mid-grey is nearer red than white.\n"
            "         Pair it with --color-space lab (WORKFLOW.md 5.2).")

    t0 = time.time()
    V, F, vcol, info = fuse(args.glb, args.geometry, args.height, args.up_axis, args.geometry_up_axis)

    if args.palette:
        palette = parse_palette(args.palette)
    else:
        palette = kmeans_palette(vcol, args.n_colors, sample=args.fit_sample)
        log(f"k-means palette (clean these up by eye, then pass --palette): "
            f"\"{','.join(to_hex(c) for c in palette)}\"")
    if args.floor_color:
        fc = parse_hex(args.floor_color)
        if not np.any(np.all(palette == fc, axis=1)):
            palette = np.vstack([palette, fc])
            log(f"--floor-color {to_hex(fc)} appended as slot {len(palette)}")
    lines, _gap = lightness_gap_report(palette)
    log("palette (sorted by Lab L):")
    for ln in lines:
        log(ln)

    snap_kw = dict(space=args.color_space, luma_weight=args.luma_weight,
                   dark_below=args.dark_below, black_chroma=args.black_chroma)
    vslot = snap(vcol, palette, **snap_kw)
    fslot = vote_faces(F, vslot, vcol, palette, snap_kw)

    opens = parse_open(args.open, palette)
    if opens:
        adj = face_adjacency(F, V)
        for slot, r in opens:
            before = region_count(fslot, slot, adj, len(F))
            fslot, removed = morph_open(fslot, slot, r, adj, len(F))
            after = region_count(fslot, slot, adj, len(F))
            log(f"--open {to_hex(palette[slot])}={r}: {removed:,} faces reassigned; "
                f"components {before[0]:,} -> {after[0]:,} (tiny <50 faces: {before[1]:,} -> {after[1]:,})")

    if args.floor_color:
        fc = parse_hex(args.floor_color)
        slot = int(np.nonzero(np.all(palette == fc, axis=1))[0][0])
        zc = V[F].mean(1)[:, 2]
        band = zc < args.floor_frac * (V[:, 2].max() - V[:, 2].min()) + V[:, 2].min()
        fslot[band] = slot
        log(f"--floor-color {to_hex(fc)}: {band.sum():,} faces below {100 * args.floor_frac:.0f}% height")

    log("face distribution:")
    for ln in distribution_lines(fslot, palette):
        log(ln)
    rep = mesh_report(V, F)
    log(f"mesh: {rep['faces']:,} faces, {fmt_extents(rep['extents'])}, watertight={rep['watertight']}, "
        f"open edges={rep['open_edges']}, bodies={rep['bodies']}")
    log(f"filaments: {len(palette)}  \"{','.join(to_hex(c) for c in palette)}\"")

    name = Path(args.output).stem
    write_outputs(args.output, V, F, fslot, palette, args.encoding, args.obj, name)
    if args.encoding == "basematerials":
        log("NOTE: basematerials does not show colour in Bambu Studio - use colorgroup for a colour deliverable")

    if args.preview is not None:
        from _render import render_views

        png = Path(args.preview) if args.preview else Path(args.output).with_name(Path(args.output).stem + "_preview.png")
        im = render_views(V, F, palette[fslot], title=f"{name} - in-memory preview (verify the FILE with render_3mf.py)")
        im.save(png)
        log(f"wrote {png}  (in-memory preview; sign-off is render_3mf.py on the shipped file)")
    log(f"done in {time.time() - t0:.1f}s")


if __name__ == "__main__":
    sys.exit(main())
