#!/usr/bin/env python3
"""Stage 3 by hand on the Tripo WEBSITE (tripo3d.ai, your subscription
credits): bring the downloaded files into the project and check them.

On the website, logged in to your account:
  1. Image to 3D: upload the APPROVED render (projects/$NAME/approved/<n>.png).
     Pick the latest model (3.5) if there is a choice; texture ON; PBR OFF if
     there is a switch (PBR bakes lighting into the texture and fights flat
     colour quantisation).
  2. Export the SAME generated model twice and download both:
       GLB, with texture            -> the colour source
       3MF (or STL) for 3D printing -> the geometry
     Both must come from the same model: Stage 4 maps the GLB's colour onto
     the geometry by position.
  3. Import them:

  python3 scripts/import_tripo_web.py projects/$NAME/models --name me \\
      --glb ~/Downloads/<model>.glb --geometry ~/Downloads/<model>.3mf

Writes <name>_textured.glb and <name>_geometry.3mf - exactly the pair
colorize_3mf.py reads - plus <name>_source.json (what came from where).
Checks, before anything is written:
  * the GLB carries colour (texture or vertex colours)
  * the geometry is watertight (FAIL otherwise; --allow-open to import anyway)
  * the two files are the same model: aligned the way colorize_3mf.py does it,
    mean distance must be under 1% of the height (FAIL otherwise;
    --allow-mismatch to import anyway)
STL vertices are welded by position (STL stores every triangle separately).

Single-colour print: add --single --height 120 to also write <name>.3mf, the
geometry scaled so its Z extent is the height (--glb is then optional).

Alternative on API credits instead: gen_textured_for_color.py / image_to_3d.py
through the Tripo MCP.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from _mesh import (UP_ROTATIONS, align_to_reference, default_up_for, fmt_extents, load_colored, load_geometry,
                   mesh_report, orient_and_normalise, weld_index)
from _threemf import write_color_3mf
from _tripo_mcp import sniff

CHECK_HEIGHT = 100.0  # mm; only for comparing the two files


def md5(p: Path) -> str:
    h = hashlib.md5()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def welded(V: np.ndarray, F: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    """Merge vertices at identical positions; drop faces that collapse."""
    scale = float((V.max(0) - V.min(0)).max()) or 1.0
    inv = weld_index(V / scale, decimals=7)
    n = int(inv.max()) + 1
    Vw = np.zeros((n, 3))
    Vw[inv] = V
    Fw = inv[F]
    keep = (Fw[:, 0] != Fw[:, 1]) & (Fw[:, 1] != Fw[:, 2]) & (Fw[:, 0] != Fw[:, 2])
    return Vw, Fw[keep], int((~keep).sum())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out_dir", help="projects/$NAME/models")
    ap.add_argument("--name", required=True, help="the approved render's name, e.g. me (for me.png)")
    ap.add_argument("--glb", help="the textured GLB downloaded from the website (colour source)")
    ap.add_argument("--geometry", required=True, help="the 3MF / STL / OBJ downloaded for printing")
    ap.add_argument("--single", action="store_true", help="also write <name>.3mf scaled to --height")
    ap.add_argument("--height", type=float, default=120.0, help="for --single (default 120 mm)")
    ap.add_argument("--allow-open", action="store_true", help="import a non-watertight geometry anyway")
    ap.add_argument("--allow-mismatch", action="store_true", help="import even if the files do not line up")
    ap.add_argument("--force", action="store_true", help="overwrite existing imports")
    a = ap.parse_args(argv)

    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    geo_src = Path(a.geometry)
    if not geo_src.is_file():
        raise SystemExit(f"{geo_src}: not found")
    if not a.glb and not a.single:
        raise SystemExit("--glb is required for the colour path (or pass --single for a one-colour print)")
    dst_glb = out / f"{a.name}_textured.glb"
    dst_geo = out / f"{a.name}_geometry.3mf"
    for d in ([dst_glb] if a.glb else []) + [dst_geo]:
        if d.exists() and not a.force:
            raise SystemExit(f"{d} exists - pass --force to replace it")
    problems = []

    # ---- geometry
    V0, F0 = load_geometry(geo_src)
    V, F, dropped = welded(V0, F0)
    r = mesh_report(V, F)
    ext = r["extents"]
    print(f"geometry {geo_src.name}: {r['faces']:,} faces, extents {ext[0]:.4g} x {ext[1]:.4g} x {ext[2]:.4g} "
          f"(as exported, file units), "
          f"watertight={r['watertight']}, open edges={r['open_edges']}, non-manifold edges="
          f"{r['nonmanifold_edges']}, bodies={r['bodies']}"
          + (f", {len(V0) - len(V):,} duplicate vertices welded" if len(V0) != len(V) else "")
          + (f", {dropped} degenerate faces dropped" if dropped else ""))
    if not r["watertight"]:
        problems.append("geometry is NOT watertight - look for a 3D-print / watertight export on the website "
                        "(or use the API path, whose tripo_convert repairs it)")
    if r["bodies"] > 1:
        print(f"  note: {r['bodies']} separate bodies (fine if intended, e.g. a detached accessory)")

    # ---- colour source + same-model check
    info = {}
    R_up = UP_ROTATIONS[default_up_for(geo_src)]  # replaced by the GLB-checked orientation below
    if a.glb:
        glb_src = Path(a.glb)
        if not glb_src.is_file():
            raise SystemExit(f"{glb_src}: not found")
        if sniff(glb_src) != "glb":
            raise SystemExit(f"{glb_src}: not a GLB file (export GLB, not GLTF/FBX/OBJ)")
        try:
            Vg, Fg, Cg = load_colored(glb_src)
        except ValueError as e:
            raise SystemExit(f"{glb_src}: {e}\n  Export the GLB WITH texture.")
        spread = float(Cg.astype(float).std(0).mean())
        print(f"colour source {glb_src.name}: {len(Fg):,} faces, colour spread {spread:.1f} (0 = one flat colour)")
        if spread < 2.0:
            problems.append("the GLB is (nearly) one flat colour - was it exported with its texture?")
        Vg_n, _ = orient_and_normalise(Vg, default_up_for(glb_src), CHECK_HEIGHT)
        Va, R_up, _score, rep = align_to_reference(V, Vg_n, CHECK_HEIGHT, preferred=default_up_for(geo_src))
        d = cKDTree(Vg_n).query(Va)[0]
        pct = 100 * d.mean() / CHECK_HEIGHT
        print(f"same-model check: {rep}; mean distance {pct:.3f}% of height, max {100 * d.max() / CHECK_HEIGHT:.2f}%")
        if pct > 1.0:
            problems.append(f"the GLB and the geometry do not line up (mean {pct:.2f}% of height > 1%) - "
                            "were both exported from the SAME generated model?")
        info = {"glb": {"file": str(glb_src), "md5": md5(glb_src), "faces": int(len(Fg))},
                "same_model_mean_pct_of_height": round(pct, 4)}

    hard = [p for p in problems
            if not (a.allow_open and "watertight" in p) and not (a.allow_mismatch and "line up" in p)]
    for p in problems:
        print(("FAIL: " if p in hard else "WARNING (allowed): ") + p)
    if hard:
        print("nothing written")
        return 1

    # ---- write
    if a.glb:
        shutil.copyfile(a.glb, dst_glb)
        print(f"wrote {dst_glb}")
    write_color_3mf(dst_geo, V, F, np.zeros(len(F), np.int64), np.zeros((1, 3), np.uint8), encoding="none",
                    name=a.name, application="figurines/import_tripo_web.py")
    print(f"wrote {dst_geo}  (bare 3MF, geometry exactly as exported; Stage 4 scales it)")
    if a.single:
        # orientation: the rotation that matched the GLB (or the format default without --glb)
        Vs = V @ R_up.T
        lo, hi = Vs.min(0), Vs.max(0)
        s = a.height / (hi[2] - lo[2])
        Vs = (Vs - lo) * s
        Vs[:, 0] -= (hi[0] - lo[0]) * s / 2
        Vs[:, 1] -= (hi[1] - lo[1]) * s / 2
        single = out / f"{a.name}.3mf"
        write_color_3mf(single, Vs, F, np.zeros(len(F), np.int64), np.zeros((1, 3), np.uint8), encoding="none",
                        name=a.name, application="figurines/import_tripo_web.py")
        rs = mesh_report(Vs, F)
        how = "orientation matched to the GLB" if a.glb else "orientation = file convention; no --glb to check it"
        print(f"wrote {single}: {fmt_extents(rs['extents'])} ({how}) - look at render_3mf.py before printing")
    (out / f"{a.name}_source.json").write_text(json.dumps({
        "made_on": "tripo website (manual download)",
        "imported": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "geometry": {"file": str(geo_src), "md5": md5(geo_src), "faces": r["faces"],
                     "watertight": r["watertight"], "bodies": r["bodies"]},
        **info, "warnings_allowed": [p for p in problems if p not in hard]}, indent=2) + "\n")
    if a.glb:
        print(f"next: palette, then colorize_3mf.py {dst_glb} --geometry {dst_geo} ... (Stage 4)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
