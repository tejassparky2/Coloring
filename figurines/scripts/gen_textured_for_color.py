#!/usr/bin/env python3
"""COLOURED path, Stage 3 on API CREDITS: two Tripo tasks off ONE model task
(WORKFLOW.md 4.2), run through the Tripo MCP (developer-account API credits -
see _tripo_mcp.py).  The default Stage 3 is the Tripo website by hand plus
import_tripo_web.py (subscription credits); use this only on API credits.

  1. tripo_image_to_3d  texture=true, pbr=false, model H3.5  -> <n>_textured.glb
     The COLOUR source.  Raw pre-repair mesh (many shells, open edges) -
     unprintable on its own.  pbr=false is deliberate: PBR bakes specular and
     lighting into the texture and defeats flat colour quantisation.
  2. tripo_convert  input=<that same task_id>, format=3MF     -> <n>_geometry.3mf
     The repaired, watertight, single-body GEOMETRY.  Arrives flat grey.

Both halves must come from the same model task: shared parentage is what puts
them in the same coordinate frame, which Stage 4 relies on.

  python3 scripts/gen_textured_for_color.py projects/$NAME/approved/me.png projects/$NAME/models

First run: prints the two MCP steps (download folders under <out_dir>/tripo/),
writes <out_dir>/<n>_TRIPO_TODO.md, exits 3.  Claude runs them through the
Tripo MCP after the user confirms the cost, then re-runs this command, which
copies the downloads to <out_dir>/<n>_textured.glb and <n>_geometry.3mf.

  ⛔ The MCP steps SPEND TRIPO CREDITS.  Only for a render a human has approved.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from _mesh import fmt_extents, load_geometry, mesh_report
from _tripo_mcp import (MODEL_VERSION, NeedsTripo, Step, abspath, clear_todo, find_download, handoff,
                        mentions, record)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image", help="the APPROVED render")
    ap.add_argument("out_dir")
    ap.add_argument("--model-version", default=MODEL_VERSION,
                    help=f"Tripo model (default {MODEL_VERSION}; the MCP's own default P2 costs ~3x more)")
    ap.add_argument("--texture-quality", choices=["standard", "detailed"], default=None,
                    help="omit for Tripo's default (standard)")
    ap.add_argument("--delight", action=argparse.BooleanOptionalAction, default=None,
                    help="remove baked lighting from the texture (omit for Tripo's default; untested in this "
                         "pipeline - compare colorize results before adopting)")
    a = ap.parse_args(argv)

    img = Path(a.image)
    if not img.is_file():
        raise SystemExit(f"{img}: not found")
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = img.stem
    glb = out / f"{stem}_textured.glb"
    geo = out / f"{stem}_geometry.3mf"
    d_tex = out / "tripo" / f"{stem}_textured"
    d_geo = out / "tripo" / f"{stem}_geometry"

    tex = find_download(d_tex, "glb")
    geom = find_download(d_geo, "3mf")
    if geom and not tex:
        raise SystemExit(f"{d_geo} exists without {d_tex}: the geometry must come from the textured task. "
                         f"Delete {d_geo} and run again.")
    if not tex:
        gen = {"input": abspath(img), "model": a.model_version, "texture": True, "pbr": False}
        if a.texture_quality:
            gen["texture_quality"] = a.texture_quality
        if a.delight is not None:
            gen["delight"] = a.delight
        return handoff([NeedsTripo(f"{stem} textured model + 3MF geometry", [
            Step("model", "tripo_image_to_3d", gen, d_tex, "colour source; pbr must stay false"),
            Step("geometry", "tripo_convert", {"input": "{model.task_id}", "format": "3MF"}, d_geo,
                 "input is the SAME task as step 'model' - shared frame for Stage 4"),
        ])], out / stem)
    if not geom:
        return handoff([NeedsTripo(f"{stem} 3MF geometry", [
            Step("geometry", "tripo_convert", {"input": tex.task_id, "format": "3MF"}, d_geo,
                 "input is the textured task - shared frame for Stage 4"),
        ])], out / stem)

    same = mentions(geom.task, tex.task_id)
    if same is False:
        raise SystemExit(f"{d_geo}/task.json: this 3MF was converted from a different task than "
                         f"{tex.task_id} - the two halves would not share a frame. Delete {d_geo} and redo "
                         f"tripo_convert with input {tex.task_id}.")
    print(f"same model task: {'confirmed' if same else 'not recorded in task.json - Stage 4 checks the fit'}"
          f" ({tex.task_id})")
    clear_todo(out / stem)
    store = out / f"{stem}_tasks.json"
    record(store, "image_to_model_textured", tex)
    record(store, "convert_3mf", geom)
    for src, dst in ((tex.model, glb), (geom.model, geo)):
        if not dst.exists() or dst.stat().st_size != src.stat().st_size:
            shutil.copyfile(src, dst)
            print(f"wrote {dst}  (from {src})")
        else:
            print(f"{dst.name}: up to date")

    V, F = load_geometry(geo)
    r = mesh_report(V, F)
    print(f"{geo.name}: {r['faces']:,} faces, {fmt_extents(r['extents'])} (unscaled), "
          f"watertight={r['watertight']}, open edges={r['open_edges']}, bodies={r['bodies']}")
    print("next: pick a palette, then colorize_3mf.py (Stage 4 - free, iterate there)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
