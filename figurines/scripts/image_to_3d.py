#!/usr/bin/env python3
"""SINGLE-COLOUR path, Stage 3 (WORKFLOW.md 4.1): approved render(s) -> 3MF
scaled so its Z extent equals --height mm.  Tripo runs through the Tripo MCP
(developer-account API credits - see _tripo_mcp.py).  The default is the Tripo
website by hand: import_tripo_web.py --single --height.

  tripo_image_to_3d texture=false pbr=false model H3.5  -> tripo_convert 3MF
  -> scale Z to --height, centre X/Y, floor at Z=0 -> <n>.3mf

  python3 scripts/image_to_3d.py projects/$NAME/approved -o projects/$NAME/models --height 120

Heights: default 120 mm; couples man 120 / woman 110 - run each person
separately (put them in approved/man and approved/woman).

First run: prints the MCP steps for every image still missing its downloads
(folders under <out>/tripo/), writes <out>/<dir>_TRIPO_TODO.md, exits 3.
Images already downloaded are finished in the same run.  For a coloured
print use gen_textured_for_color.py instead: it is a different Tripo call
(textured), not something you can bolt on afterwards.

  ⛔ The MCP steps SPEND TRIPO CREDITS.  Only for renders a human has approved.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from _mesh import fmt_extents, load_geometry, mesh_report
from _threemf import write_color_3mf
from _tripo_mcp import MODEL_VERSION, NeedsTripo, Step, abspath, clear_todo, find_download, handoff, record
from _util import list_images


def process(img: Path, out: Path, height: float, model_version: str):
    stem = img.stem
    final = out / f"{stem}.3mf"
    if final.exists():
        print(f"{stem}: {final.name} exists - skipping")
        return
    d_mod = out / "tripo" / f"{stem}_model"
    d_geo = out / "tripo" / f"{stem}_geometry"
    mod = find_download(d_mod, "glb")
    geom = find_download(d_geo, "3mf")
    if not mod:
        if geom:
            raise SystemExit(f"{d_geo} exists without {d_mod}; delete {d_geo} and run again")
        raise NeedsTripo(f"{stem} single-colour model", [
            Step(f"{stem}_model", "tripo_image_to_3d",
                 {"input": abspath(img), "model": model_version, "texture": False, "pbr": False}, d_mod),
            Step(f"{stem}_geometry", "tripo_convert", {"input": f"{{{stem}_model.task_id}}", "format": "3MF"},
                 d_geo, "input is the task from the step before"),
        ])
    if not geom:
        raise NeedsTripo(f"{stem} 3MF", [
            Step(f"{stem}_geometry", "tripo_convert", {"input": mod.task_id, "format": "3MF"}, d_geo)])
    store = out / f"{stem}_tasks.json"
    record(store, "image_to_model", mod)
    record(store, "convert_3mf", geom)
    V, F = load_geometry(geom.model)
    lo, hi = V.min(0), V.max(0)
    s = height / (hi[2] - lo[2])
    V = (V - lo) * s
    V[:, 0] -= (hi[0] - lo[0]) * s / 2
    V[:, 1] -= (hi[1] - lo[1]) * s / 2
    write_color_3mf(final, V, F, np.zeros(len(F), np.int64), np.zeros((1, 3), np.uint8),
                    encoding="none", name=stem, application="figurines/image_to_3d.py")
    r = mesh_report(V, F)
    print(f"wrote {final}: {r['faces']:,} faces, {fmt_extents(r['extents'])}, "
          f"watertight={r['watertight']}, bodies={r['bodies']}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="approved render, or a directory of them")
    ap.add_argument("-o", "--output-dir", required=True)
    ap.add_argument("--height", type=float, default=120.0, help="target Z height in mm (default 120)")
    ap.add_argument("--model-version", default=MODEL_VERSION)
    ap.add_argument("-n", "--limit", type=int, default=None, help="only the first N images")
    a = ap.parse_args(argv)
    out = Path(a.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    needs = []
    for img in list_images(a.input, a.limit):
        try:
            process(img, out, a.height, a.model_version)
        except NeedsTripo as n:
            needs.append(n)
    if needs:
        return handoff(needs, out / Path(a.input).stem)
    clear_todo(out / Path(a.input).stem)
    return 0


if __name__ == "__main__":
    sys.exit(main())
