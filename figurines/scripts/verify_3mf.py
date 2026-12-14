#!/usr/bin/env python3
"""Structural verification of 3MF deliverables (WORKFLOW.md 6.2).

Checking the triangles is not enough: what places a model on the plate is the
<build> item, not the mesh.  Two parts once shipped blank after passing every
triangle-level check.  This tool checks, per file:

  * zip integrity and entry order ([Content_Types].xml first), _rels/.rels
  * <build> has items; every item / component resolves to a real object
  * an INDEPENDENT trimesh.load() of the file - `KeyError: 'world'` means the
    build graph is empty and is a hard FAIL, never a quirk
  * geometry per placed mesh: W x D x H, watertight, open / non-manifold
    edges, body count (and --height if given)
  * filaments: colour encoding, indices in range, palette, face distribution,
    slot budget (--slots)

  python3 scripts/verify_3mf.py models/*.3mf [--height 120] [--slots 4]

Exit status is non-zero if any file FAILs.
"""

from __future__ import annotations

import argparse
import sys
import zipfile
from pathlib import Path

import numpy as np
from lxml import etree

from _color import to_hex
from _mesh import fmt_extents, mesh_report
from _threemf import Package, flatten

PASS, WARN, FAIL, INFO = "PASS", "WARN", "FAIL", "INFO"


class Report:
    def __init__(self, name):
        self.name = name
        self.items: list[tuple[str, str]] = []

    def add(self, level, msg):
        self.items.append((level, msg))

    @property
    def failed(self):
        return any(lv == FAIL for lv, _ in self.items)

    def print(self):
        print(f"\n=== {self.name}")
        for lv, msg in self.items:
            print(f"  [{lv}] {msg}")
        print(f"  => {'FAIL' if self.failed else 'PASS'}")


def check_zip(path: Path, r: Report) -> bool:
    try:
        with zipfile.ZipFile(path) as z:
            bad = z.testzip()
            names = z.namelist()
    except (zipfile.BadZipFile, OSError) as e:
        r.add(FAIL, f"not a readable zip: {e}")
        return False
    if bad:
        r.add(FAIL, f"corrupt zip entry: {bad}")
        return False
    if "[Content_Types].xml" not in names:
        r.add(FAIL, "missing [Content_Types].xml")
        return False
    if names[0] != "[Content_Types].xml":
        r.add(WARN, f"[Content_Types].xml is entry #{names.index('[Content_Types].xml') + 1}, not first "
                    "(strict readers expect it first)")
    else:
        r.add(PASS, "zip entry order: [Content_Types].xml first")
    if "_rels/.rels" not in names:
        r.add(FAIL, "missing _rels/.rels (no start part)")
        return False
    return True


def check_structure(pkg: Package, r: Report) -> bool:
    if pkg.root_path not in pkg.names:
        r.add(FAIL, f"_rels/.rels points at {pkg.root_path}, which is not in the archive")
        return False
    try:
        root = pkg.model()
    except etree.XMLSyntaxError as e:
        r.add(FAIL, f"{pkg.root_path} is not valid XML: {e}")
        return False
    if not root.has_build or not root.build:
        r.add(FAIL, "<build> has NO items - the slicer opens a blank plate ('no geometry data'), "
                    "however many triangles the file holds")
        return False
    r.add(PASS, f"<build>: {len(root.build)} item(s)")
    ok = True
    rels_targets = set()
    if "3D/_rels/3dmodel.model.rels" in pkg.names:
        rel = etree.fromstring(pkg.zip.read("3D/_rels/3dmodel.model.rels"))
        rels_targets = {e.get("Target", "").lstrip("/") for e in rel}
    for path, oid, _T in root.build:
        mf = pkg.model(path) if path else root
        if oid not in mf.objects:
            r.add(FAIL, f"build item -> object {oid} does not exist in {mf.path}")
            ok = False
            continue
        for cpath, coid, _cT in mf.objects[oid].components:
            target = (cpath or mf.path).lstrip("/")
            if target not in pkg.names:
                r.add(FAIL, f"component -> {cpath}: file not in archive")
                ok = False
                continue
            if cpath and target != pkg.root_path and target not in rels_targets:
                r.add(WARN, f"component file {target} is not listed in 3D/_rels/3dmodel.model.rels")
            if coid not in pkg.model(target).objects:
                r.add(FAIL, f"component -> object {coid} not found in {target}")
                ok = False
    if ok:
        r.add(PASS, "every build item and component resolves")
    return ok


def check_trimesh(path: Path, own_faces: int, r: Report):
    import trimesh

    try:
        s = trimesh.load(str(path), process=False)
    except KeyError as e:
        if "world" in str(e):
            r.add(FAIL, "independent trimesh.load(): KeyError 'world' - the build graph places nothing. "
                        "This is THE tell for a file that opens blank; never wave it away.")
        else:
            r.add(FAIL, f"independent trimesh.load() raised KeyError {e}")
        return
    except Exception as e:  # noqa: BLE001 - any loader failure is a finding
        r.add(FAIL, f"independent trimesh.load() failed: {type(e).__name__}: {e}")
        return
    m = s.to_geometry() if isinstance(s, trimesh.Scene) else s
    nf = len(m.faces) if hasattr(m, "faces") else 0
    if nf == 0:
        r.add(FAIL, "independent trimesh.load(): no faces")
    elif nf != own_faces:
        r.add(WARN, f"independent trimesh.load(): {nf:,} faces vs {own_faces:,} from the build graph")
    else:
        r.add(PASS, f"independent trimesh.load(): {nf:,} faces, matches the build graph")


def check_geometry(inst, r: Report, height, tol):
    allV = np.concatenate([i.V for i in inst])
    for k, it in enumerate(inst):
        rep = mesh_report(it.V, it.F)
        label = f"mesh {k + 1} (object {it.obj_id} in {it.obj_path})"
        r.add(INFO, f"{label}: {rep['faces']:,} faces, {fmt_extents(rep['extents'])}")
        if rep["watertight"]:
            r.add(PASS, f"{label}: watertight, bodies={rep['bodies']}")
        else:
            r.add(WARN, f"{label}: NOT watertight - open edges {rep['open_edges']:,}, "
                        f"non-manifold edges {rep['nonmanifold_edges']:,}, bodies={rep['bodies']} "
                        "(sub-nozzle slivers are auto-repaired by Bambu; large counts are not)")
        if rep["bodies"] > 1:
            r.add(INFO, f"{label}: {rep['bodies']} bodies (expected for merged split groups; "
                        "Bambu lists them as separate parts)")
    ext = allV.max(0) - allV.min(0)
    r.add(INFO, f"overall: {fmt_extents(ext)}, floor z={allV[:, 2].min():.3f}")
    if height is not None:
        if abs(ext[2] - height) <= tol:
            r.add(PASS, f"height {ext[2]:.2f} mm (target {height:g})")
        else:
            r.add(FAIL, f"height {ext[2]:.2f} mm, target {height:g} +/- {tol:g}")


def check_filaments(pkg: Package, inst, r: Report, slots):
    pal_cfg = pkg.project_palette()
    file_cols: set[str] = set()
    for k, it in enumerate(inst):
        label = f"mesh {k + 1}"
        n = len(it.F)
        if it.kind == "none":
            r.add(INFO, f"{label}: no colour information (single filament)")
            file_cols.add("default")
            continue
        if it.kind == "basematerials":
            r.add(WARN, f"{label}: colour is <basematerials> - Bambu Studio shows NO colour for this; "
                        "use colorgroup for a colour deliverable")
        if it.kind == "paint":
            if not pal_cfg:
                r.add(FAIL, f"{label}: paint_color codes but no filament_colour in Metadata/project_settings.config")
            states = sorted(it.states or [])
            if pal_cfg and states and max(states) > len(pal_cfg):
                r.add(FAIL, f"{label}: references filament slot {max(states)} but the project has "
                            f"{len(pal_cfg)} filament(s)")
            used = [s for s in states]
            hexes = [(pal_cfg[s - 1] if pal_cfg and s <= len(pal_cfg) else "?") for s in used]
            r.add(INFO, f"{label}: paint_color slots {used} -> {hexes}")
            file_cols.update(hexes)
            n_used = len(used)
        else:
            bad = (it.slot < 0) | (it.slot >= len(it.palette))
            if bad.any():
                r.add(FAIL, f"{label}: {int(bad.sum()):,} triangles have no/out-of-range colour index")
            used_idx = np.unique(it.slot[~bad])
            hexes = [to_hex(it.palette[i]) for i in used_idx]
            r.add(INFO, f"{label}: {it.kind} with {len(it.palette)} colour(s), {len(used_idx)} used: {hexes}")
            file_cols.update(hexes)
            n_used = len(used_idx)
        slot = np.clip(it.slot, 0, len(it.palette) - 1)
        counts = np.bincount(slot, minlength=len(it.palette))
        dist = ", ".join(f"{to_hex(it.palette[i])} {100 * c / n:.1f}%" for i, c in enumerate(counts) if c)
        r.add(INFO, f"{label}: face distribution {dist}")
        if slots is not None:
            if n_used > slots:
                r.add(FAIL, f"{label}: needs {n_used} filaments, budget is {slots}")
            else:
                r.add(PASS, f"{label}: {n_used} filament(s) within the {slots}-slot budget")
    if pal_cfg:
        r.add(INFO, f"project filament_colour ({len(pal_cfg)}): {pal_cfg}")
    if slots is not None and len(inst) > 1 and len(file_cols) > slots:
        r.add(WARN, f"whole file references {len(file_cols)} colours (> {slots}); fine only if the "
                    "objects are printed separately")


def verify(path: Path, height=None, tol=0.5, slots=None) -> Report:
    r = Report(str(path))
    if not check_zip(path, r):
        return r
    pkg = Package(path)
    try:
        if not check_structure(pkg, r):
            # still run the independent load so its verdict is on record
            check_trimesh(path, 0, r)
            return r
        inst = flatten(pkg)
        nf = sum(len(i.F) for i in inst)
        if nf == 0:
            r.add(FAIL, "build graph resolves but places zero triangles")
            return r
        check_trimesh(path, nf, r)
        check_geometry(inst, r, height, tol)
        check_filaments(pkg, inst, r, slots)
        if pkg.is_bambu_project():
            r.add(INFO, "structure: Bambu project (mesh in separate object file) - OK as splitter input")
        elif any(i.kind == "paint" for i in inst):
            r.add(WARN, "paint_color in a bare 3MF (mesh and <build> in one file)")
    finally:
        pkg.close()
    return r


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+")
    ap.add_argument("--height", type=float, help="expected overall Z height, mm")
    ap.add_argument("--tol", type=float, default=0.5, help="height tolerance, mm")
    ap.add_argument("--slots", type=int, help="printer filament slots: FAIL any mesh that needs more")
    a = ap.parse_args(argv)
    failed = 0
    for f in a.files:
        r = verify(Path(f), a.height, a.tol, a.slots)
        r.print()
        failed += r.failed
    print(f"\n{len(a.files) - failed}/{len(a.files)} file(s) passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
