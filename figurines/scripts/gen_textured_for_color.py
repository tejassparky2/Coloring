#!/usr/bin/env python3
"""COLOURED path, Stage 3: two Tripo calls off ONE model task (WORKFLOW.md 4.2).

  1. image-to-model, texture=True, pbr=False -> <n>_textured.glb
     The COLOUR source.  Raw pre-repair mesh (many shells, open edges) -
     unprintable on its own.  pbr=False is deliberate: PBR bakes specular and
     lighting into the texture and defeats flat colour quantisation.
  2. models/convert, format=3MF, input=<that same task> -> <n>_geometry.3mf
     The repaired, watertight, single-body GEOMETRY.  Arrives flat grey.

Both halves must come from the same model task: shared parentage is what puts
them in the same coordinate frame, which Stage 4 relies on.

Positional arguments only:
  python3 scripts/gen_textured_for_color.py projects/$NAME/approved/me.png projects/$NAME/models

Task ids go to <out_dir>/<n>_tasks.json BEFORE polling; a re-run resumes them.

  ⛔ SPENDS TRIPO CREDITS.  Only run on a render a human has approved.
"""

from __future__ import annotations

import argparse
import sys
import zipfile
from pathlib import Path

from _mesh import fmt_extents, load_geometry, mesh_report
from _tripo import MODEL_VERSION, TaskStore, Tripo, fetch_output, run_task


def is_glb(p: Path) -> bool:
    with open(p, "rb") as f:
        return f.read(4) == b"glTF"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image", help="the APPROVED render")
    ap.add_argument("out_dir")
    ap.add_argument("--model-version", default=MODEL_VERSION)
    ap.add_argument("--texture-quality", choices=["standard", "detailed"], default=None,
                    help="omit for Tripo's default (standard)")
    ap.add_argument("--delight", action="store_true",
                    help="ask Tripo to remove baked lighting (untested in this pipeline - compare before adopting)")
    a = ap.parse_args(argv)

    img = Path(a.image)
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = img.stem
    glb = out / f"{stem}_textured.glb"
    geo = out / f"{stem}_geometry.3mf"
    if glb.exists() and geo.exists():
        print(f"{stem}: {glb.name} and {geo.name} exist - skipping (delete to regenerate)")
        return 0

    tripo = Tripo()
    store = TaskStore(out / f"{stem}_tasks.json")

    if store.get("image_to_model_textured"):
        model_task = run_task(tripo, store, "image_to_model_textured", "", {}, f"{stem} model")
    else:
        token = tripo.upload(img)
        body = {"input": token, "model": a.model_version, "texture": True, "pbr": False}
        if a.texture_quality:
            body["texture_quality"] = a.texture_quality
        if a.delight:
            body["delight"] = True
        print(f"{stem}: image-to-model {body}")
        model_task = run_task(tripo, store, "image_to_model_textured", "/generation/image-to-model", body,
                              f"{stem} model")
    model_tid = store.get("image_to_model_textured")

    if not glb.exists():
        fetch_output(tripo, model_task, glb)
        if not is_glb(glb):
            raise SystemExit(f"{glb}: download is not a GLB (check the task's output format)")
        print(f"wrote {glb}")

    # format must be 3MF: there is no GLB convert target (v2 returned HTTP 400 for glb)
    conv = run_task(tripo, store, "convert_3mf", "/models/convert", {"input": model_tid, "format": "3MF"},
                    f"{stem} convert")
    if not geo.exists():
        fetch_output(tripo, conv, geo)
        if not zipfile.is_zipfile(geo):
            raise SystemExit(f"{geo}: download is not a 3MF/zip")
        print(f"wrote {geo}")

    V, F = load_geometry(geo)
    r = mesh_report(V, F)
    print(f"{geo.name}: {r['faces']:,} faces, {fmt_extents(r['extents'])} (unscaled), "
          f"watertight={r['watertight']}, open edges={r['open_edges']}, bodies={r['bodies']}")
    print("next: pick a palette, then colorize_3mf.py (Stage 4 - free, iterate there)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
