#!/usr/bin/env python3
"""Bridge: bare colorgroup 3MF -> real Bambu project with `paint_color`.
REQUIRED before splitting (WORKFLOW.md 7.2).

Stage 4 output is bare: mesh and <build> share 3D/3dmodel.model.  A Bambu
project keeps the mesh in 3D/Objects/object_N.model and only components +
<build> in the root model.  The splitter swaps a new mesh into the object
file; on a bare file that file IS the build-bearing root, so the swap would
empty <build> and Bambu would open a blank plate.

The mesh is copied verbatim (the <vertex> run is copied byte-for-byte, the
triangle indices unchanged); only the colour encoding and the project shell
change.  Colour slot k (0-based) becomes paint_color for extruder k+1:
"4", "8", "0C", "1C", "2C", ...

  python3 scripts/colorgroup_to_painted.py models/me_colored.3mf -o models/me_painted.3mf

--template <project.3mf>: take Metadata/project_settings.config (printer,
process, filament presets) from a project saved by Bambu Studio for your
printer; only filament_colour is rewritten.  Without it a minimal settings
file is written and Bambu fills in its defaults - fine for splitting, but a
template gives you the exact presets.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

from _color import to_hex
from _threemf import (
    PROJECT_SETTINGS,
    Package,
    encode_state,
    extract_vertices_xml,
    flatten,
    place_on_plate,
    resize_project_settings,
    write_bambu_project,
)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="bare colour 3MF from colorize_3mf.py / segment_paint_3mf.py")
    ap.add_argument("-o", "--output", required=True)
    ap.add_argument("--template", help="a Bambu Studio project (.3mf) to take printer/filament settings from")
    ap.add_argument("--name", help="object name shown in Bambu (default: input stem)")
    ap.add_argument("--plate-center", default="128,128", help="X,Y of the plate centre, mm (256 bed: 128,128)")
    a = ap.parse_args(argv)

    src = Path(a.input)
    out = Path(a.output)
    if out.resolve() == src.resolve():
        raise SystemExit("refusing to overwrite the input; choose a different -o")
    pkg = Package(src)
    if pkg.is_bambu_project():
        raise SystemExit(f"{src} is already a Bambu project (mesh in a separate object file); nothing to do")
    inst = flatten(pkg)
    if not inst:
        raise SystemExit(f"{src}: <build> places no geometry - fix the source first (verify_3mf.py)")
    kinds = {i.kind for i in inst}
    if kinds - {"colorgroup", "basematerials"}:
        raise SystemExit(f"{src}: expected per-triangle colorgroup colour, found {sorted(kinds)}")

    # one project palette across all placed meshes (normally exactly one)
    pal_hex: list[str] = []
    for it in inst:
        for c in it.palette:
            h = to_hex(c)
            if h not in pal_hex:
                pal_hex.append(h)
    if len(pal_hex) > 18:
        raise SystemExit(f"{len(pal_hex)} colours; paint_color encodes at most 18 extruders")

    cx, cy = (float(v) for v in a.plate_center.split(","))
    root_bytes = pkg.zip.read(pkg.root_path)
    root = pkg.model()
    objects = []
    for k, it in enumerate(inst):
        ob = (pkg.model(it.obj_path)).objects[it.obj_id]
        remap = np.array([pal_hex.index(to_hex(c)) for c in it.palette])
        states = remap[np.clip(it.slot, 0, len(it.palette) - 1)] + 1
        table = {s: encode_state(int(s)) for s in np.unique(states)}
        codes = np.array([table[s] for s in states.tolist()], dtype=object)
        # local mesh is copied as authored; placement goes in the build transform
        T_item = root.build[it.item_index][2]
        T = place_on_plate(ob.V, T_item, (cx, cy))
        vx = extract_vertices_xml(root_bytes, it.obj_id) if it.obj_path == pkg.root_path else None
        name = a.name or src.stem
        objects.append(dict(name=name if len(inst) == 1 else f"{name}_{k + 1}", V=ob.V, F=ob.F,
                            codes=codes, T=T, vertices_xml=vx, states=states))
        used = {int(s): table[s] for s in np.unique(states)}
        print(f"mesh {k + 1}: {len(ob.F):,} faces, {len(ob.V):,} vertices; "
              + ", ".join(f"slot {s} {pal_hex[s - 1]} -> paint_color \"{c}\"" for s, c in sorted(used.items())))

    cfg = None
    meta = {}
    if a.template:
        tpl = Package(a.template)
        if PROJECT_SETTINGS not in tpl.names:
            raise SystemExit(f"--template {a.template} has no {PROJECT_SETTINGS}; save a project from Bambu Studio")
        cfg = resize_project_settings(json.loads(tpl.zip.read(PROJECT_SETTINGS)), pal_hex)
        meta = {k: v for k, v in tpl.model().metadata.items() if k in ("Application", "BambuStudio:3mfVersion")}
        tpl.close()
        print(f"project settings from template {a.template}")
    else:
        print("project settings: minimal built-in (pass --template <Bambu project> for exact printer presets)")
    pkg.close()

    write_bambu_project(out, objects, pal_hex, project_settings=cfg, root_metadata=meta)
    print(f"filaments ({len(pal_hex)}): {pal_hex}")

    # self-check: the written project must place the same triangles with the same colours
    chk = Package(out)
    got = flatten(chk)
    ok = chk.is_bambu_project() and len(got) == len(objects)
    for g, o in zip(got, objects):
        ok &= len(g.F) == len(o["F"]) and np.array_equal(g.F, o["F"])
        ok &= np.array_equal(g.slot + 1, o["states"])  # same filament on every triangle
    chk.close()
    if not ok:
        raise SystemExit("self-check FAILED: re-read project does not match")
    print(f"wrote {out}  (self-check: Bambu structure, {sum(len(o['F']) for o in objects):,} faces placed)")
    print(f"next: python3 scripts/verify_3mf.py {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
