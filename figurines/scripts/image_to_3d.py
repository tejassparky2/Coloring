#!/usr/bin/env python3
"""SINGLE-COLOUR path, Stage 3 (WORKFLOW.md 4.1): approved render(s) -> 3MF
scaled so its Z extent equals --height mm.

  image-to-model texture=False pbr=False (model v3.1-20260211)
  -> models/convert format=3MF -> download -> scale Z to --height,
     centre X/Y, floor at Z=0 -> <n>.3mf

  python3 scripts/image_to_3d.py projects/$NAME/approved -o projects/$NAME/models --height 120

Heights: default 120 mm; couples man 120 / woman 110 - run each person
separately (put them in approved/man and approved/woman).

Task ids go to <out>/<n>_tasks.json BEFORE polling; a re-run resumes them.
For a coloured print use gen_textured_for_color.py instead: it is a different
Tripo call (textured), not something you can bolt on afterwards.

  ⛔ SPENDS TRIPO CREDITS.  Only run on renders a human has approved.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from _mesh import fmt_extents, load_geometry, mesh_report
from _threemf import write_color_3mf
from _tripo import MODEL_VERSION, TaskStore, Tripo, fetch_output, run_task
from _util import add_batch_args, list_images, run_batch


def process(img: Path, out: Path, height: float, tripo: Tripo, model_version: str):
    stem = img.stem
    final = out / f"{stem}.3mf"
    if final.exists():
        print(f"{stem}: {final.name} exists - skipping")
        return
    store = TaskStore(out / f"{stem}_tasks.json")
    if store.get("image_to_model"):
        run_task(tripo, store, "image_to_model", "", {}, f"{stem} model")
    else:
        token = tripo.upload(img)
        run_task(tripo, store, "image_to_model", "/generation/image-to-model",
                 {"input": token, "model": model_version, "texture": False, "pbr": False}, f"{stem} model")
    conv = run_task(tripo, store, "convert_3mf", "/models/convert",
                    {"input": store.get("image_to_model"), "format": "3MF"}, f"{stem} convert")
    raw = out / f"{stem}_raw.3mf"
    if not raw.exists():
        fetch_output(tripo, conv, raw)
    V, F = load_geometry(raw)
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
    add_batch_args(ap, workers_default=3)
    a = ap.parse_args(argv)
    out = Path(a.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    tripo = Tripo()
    imgs = list_images(a.input, a.limit)
    fails = run_batch(lambda p: process(p, out, a.height, tripo, a.model_version), imgs, a.workers, lambda p: p.name)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
