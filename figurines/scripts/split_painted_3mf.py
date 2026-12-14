#!/usr/bin/env python3
"""Split an already-painted Bambu project into semantic parts so no single
part needs more filaments than the printer has slots (WORKFLOW.md section 7).
The paint carries over face-by-face; nothing is repainted.

Why it works (EXP-021): Bambu stores paint as a per-triangle attribute on the
unmodified mesh; Tripo /mesh/segment is a lossless partition, not a resample;
so a centroid KDTree from part faces back to source faces transfers paint at
0.000 mm.  ~97% of faces inherit verbatim, the rest is interior cap geometry.

INPUT MUST BE A REAL BAMBU PROJECT (mesh in 3D/Objects/...).  A bare 3MF
hard-stops - run colorgroup_to_painted.py first, or the parts open blank.

  # pass 1 - segment, close with quick_cap, report the parts
  python3 scripts/split_painted_3mf.py models/me_painted.3mf -o models/split

  The two Tripo steps run through the Tripo MCP (~30-40 credits total): the
  first run prints the tripo_segment step and exits 3; after it is
  downloaded, the next run checks the match error and only then asks for
  tripo_mesh_complete (quick_cap), exit 3 again; the run after that reports
  the parts.  See _tripo_mcp.py.

  # pass 2 - group + write (the Tripo downloads are cached: free)
  python3 scripts/split_painted_3mf.py models/me_painted.3mf -o models/split \\
      --group HEAD=0 --group BODY=1,2,3 --sweep HEAD=1C --sweep BODY=4

Codes are slot indices, not colours: "4","8","0C","1C","2C" = slots 1..5.  The
real colours are read from Metadata/project_settings.config - never
rank-matched against your colorize palette (the client may have repainted).

The client's painted file is never written: md5 is checked before and after.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from _mesh import body_labels, face_adjacency, mesh_report
from _render import distinct_colors, render_views
from _segment import load_parts, make_transform, match_error, quick_cap, segment
from _threemf import (
    MODEL_SETTINGS,
    PROJECT_SETTINGS,
    Package,
    apply_T,
    decode_code,
    encode_state,
    flatten,
    md5_file,
    object_model_xml,
    write_bambu_project,
)
from _tripo_mcp import NeedsTripo, clear_todo, handoff


def log(*a):
    print(*a, flush=True)


class CodeBook:
    """Unique paint_color strings -> leaf-state sets, decoded once."""

    def __init__(self, default_state: int):
        self.default = default_state
        self.cache: dict[str, set[int]] = {}

    def states(self, code: str) -> set[int]:
        if code not in self.cache:
            self.cache[code] = {s or self.default for s, _ in decode_code(code)}
        return self.cache[code]

    def has(self, codes: np.ndarray, state: int) -> np.ndarray:
        uniq, inv = np.unique(codes.astype(str), return_inverse=True)
        hit = np.array([state in self.states(c) for c in uniq])
        return hit[inv.ravel()]

    def inventory(self, codes: np.ndarray) -> dict[int, float]:
        """state -> fraction of faces whose leaves include it."""
        uniq, inv, cnt = np.unique(codes.astype(str), return_inverse=True, return_counts=True)
        out: dict[int, float] = {}
        for c, n in zip(uniq, cnt):
            for s in self.states(c):
                out[s] = out.get(s, 0) + n
        tot = len(codes)
        return {s: v / tot for s, v in sorted(out.items())}


def state_of(code: str) -> int:
    leaves = decode_code(code)
    if len({s for s, _ in leaves}) != 1:
        raise SystemExit(f"paint code {code!r} is not a single-slot code")
    return leaves[0][0]


def fmt_inv(inv: dict[int, float], palette) -> str:
    return ", ".join(f"{s}:{palette[s - 1] if s <= len(palette) else '?'}({encode_state(s)}) {100 * f:.1f}%"
                     for s, f in inv.items())


def transfer_codes(src_cent_tree, src_codes, PV, PF, cap_tol):
    d, idx = src_cent_tree.query(PV[PF].mean(1))
    return src_codes[idx], d > cap_tol, d


def sweep(V, F, codes, book: CodeBook, state: int):
    """Reassign faces that reference `state` to their neighbours' codes."""
    bad = book.has(codes, state)
    n_bad = int(bad.sum())
    if not n_bad:
        return codes, 0
    adj = face_adjacency(F, V)
    a, b = adj[:, 0], adj[:, 1]
    out = codes.copy()
    uniq, inv = np.unique(out.astype(str), return_inverse=True)
    ids = inv.ravel().copy()
    pending = bad.copy()
    for _ in range(100_000):
        if not pending.any():
            break
        cand = {}
        for p, q in ((a, b), (b, a)):
            m = pending[p] & ~pending[q]
            for f, c in zip(p[m].tolist(), ids[q[m]].tolist()):
                cand.setdefault(f, {}).setdefault(c, 0)
                cand[f][c] += 1
        if not cand:
            break
        for f, votes in cand.items():
            ids[f] = max(votes, key=votes.get)
            pending[f] = False
    out = uniq[ids].astype(object)
    return out, n_bad - int(pending.sum())


def parse_kv(specs, what):
    out = {}
    for s in specs or []:
        if "=" not in s:
            raise SystemExit(f"--{what} {s!r}: expected NAME=...")
        k, v = s.split("=", 1)
        out.setdefault(k, []).append(v)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="painted Bambu project (.3mf) - read only")
    ap.add_argument("-o", "--out", required=True, help="output directory (cache lives here too)")
    ap.add_argument("--granularity", choices=["simple", "balanced", "detailed"], default="simple")
    ap.add_argument("--group", action="append", metavar="NAME=idx,idx", help="parts in one output (pass 2)")
    ap.add_argument("--sweep", action="append", metavar="NAME=code", help="reassign stray paint code in a group")
    ap.add_argument("--remap", action="append", metavar="NAME=FROM:TO", help="recode FROM->TO in a group")
    ap.add_argument("--drop-detached", type=float, metavar="MM", help="drop shells smaller than MM in a group")
    ap.add_argument("--single-file", action="store_true", help="one 3MF, every group its own object")
    ap.add_argument("--slots", type=int, help="printer slot budget, for the report")
    ap.add_argument("--allow-match-error", action="store_true", help="proceed even if match error != 0.000")
    a = ap.parse_args(argv)

    src = Path(a.input)
    out = Path(a.out)
    md5_before = md5_file(src)
    pkg = Package(src)
    if not pkg.is_bambu_project():
        pkg.close()
        raise SystemExit(
            f"{src} is a BARE 3MF (mesh and <build> in one file). Splitting it would empty <build> and every "
            "part would open on a blank plate. Convert first:\n"
            f"  python3 scripts/colorgroup_to_painted.py {src} -o {src.with_name(src.stem + '_painted.3mf')}")
    inst = flatten(pkg)
    if len(inst) != 1:
        raise SystemExit(f"expected exactly one placed mesh, found {len(inst)}")
    it = inst[0]
    obj_entry, obj_id = it.obj_path, it.obj_id
    ob = pkg.model(obj_entry).objects[obj_id]
    palette = pkg.project_palette()
    if not palette:
        raise SystemExit(f"no filament_colour in {PROJECT_SETTINGS}")
    root_T = pkg.model().build[it.item_index][2]
    root_oid = pkg.model().build[it.item_index][1]
    for p, oid, T in [(c[0], c[1], c[2]) for c in pkg.model().objects[root_oid].components]:
        root_T = root_T @ T  # world = item @ component
    book = CodeBook(pkg.object_extruders().get(root_oid, 1))
    V0, F0 = ob.V, ob.F
    codes0 = ob.paint.astype(object)
    log(f"source: {src.name}  {len(F0):,} faces, mesh in {obj_entry} (object {obj_id})")
    log(f"palette from {PROJECT_SETTINGS}: {palette}")
    log(f"source inventory: {fmt_inv(book.inventory(codes0), palette)}")

    out.mkdir(parents=True, exist_ok=True)
    cache = out / "cache"
    tag = src.stem
    try:
        seg = segment(V0, F0, cache, a.granularity, tag)
    except NeedsTripo as n:
        pkg.close()
        return handoff([n], cache / tag)
    parts = load_parts(seg.model)
    fn, rep = make_transform(parts, V0, seg.task)
    log(rep)
    seg_mm = [(n, fn(PV), PF) for n, PV, PF in parts]
    mean, mx, exact = match_error(seg_mm, V0)
    log(f"match error (segmentation vs source): mean {mean:.3f} mm, max {mx:.3f} mm "
        f"({100 * exact:.2f}% of part vertices within 0.0001 mm)")
    if (mean >= 5e-4 or mx >= 5e-4) and not a.allow_match_error:
        raise SystemExit("match error must read 0.000 mm mean and max - the alignment is wrong. Stop and fix it "
                         "(scene.graph transforms applied? ONE global affine?) - or --allow-match-error.")

    try:
        capped = quick_cap(seg, cache, tag)
    except NeedsTripo as n:
        pkg.close()
        return handoff([n], cache / tag)
    clear_todo(cache / tag)
    closed = load_parts(capped.model)
    by_name = {n: (n, fn(PV), PF) for n, PV, PF in closed}
    closed_mm = []
    for n, PV, _ in seg_mm:
        if n in by_name:
            closed_mm.append(by_name[n])
        else:  # names lost: nearest bbox centre
            c = (PV.min(0) + PV.max(0)) / 2
            best = min(by_name.values(), key=lambda p: np.linalg.norm((p[1].min(0) + p[1].max(0)) / 2 - c))
            closed_mm.append(best)

    src_tree = cKDTree(V0[F0].mean(1))
    ext = (V0.max(0) - V0.min(0)).max()
    cap_tol = 1e-4 * ext
    part_codes, part_caps = [], []
    log(f"\n{len(seg_mm)} parts (largest first; check which is the head - do not assume part_0):")
    log("  idx  name              faces   caps   z-range world (mm)   drift(mm)  inventory")
    for i, ((n, PV, PF), (_, CV, CF)) in enumerate(zip(seg_mm, closed_mm)):
        c, cap, d = transfer_codes(src_tree, codes0, CV, CF, cap_tol)
        vd = cKDTree(V0).query(CV)[0]
        drift = float(np.median(vd[vd < 0.5])) if (vd < 0.5).any() else float("nan")
        part_codes.append(c)
        part_caps.append(cap)
        W = apply_T(root_T, CV)
        log(f"  {i:>3}  {n[:16]:<16} {len(CF):>8,} {int(cap.sum()):>6,}  {W[:, 2].min():7.1f}-{W[:, 2].max():7.1f}"
            f"      {drift:.4f}   {fmt_inv(book.inventory(c), palette)}")

    cols = distinct_colors(len(closed_mm))
    allV = np.concatenate([apply_T(root_T, p[1]) for p in closed_mm])
    offs = np.cumsum([0] + [len(p[1]) for p in closed_mm[:-1]])
    allF = np.concatenate([p[2] + o for p, o in zip(closed_mm, offs)])
    allC = np.concatenate([np.tile(cols[i], (len(p[2]), 1)) for i, p in enumerate(closed_mm)])
    prev = out / f"{tag}_parts.png"
    render_views(allV, allF, allC, title=f"{tag}: parts (largest first)",
                 legend=[(f"#{c[0]:02X}{c[1]:02X}{c[2]:02X}", f"part {i}") for i, c in enumerate(cols)]).save(prev)
    log(f"\nparts preview: {prev}")
    (out / f"{tag}_parts.json").write_text(json.dumps(
        [{"idx": i, "name": n, "faces": int(len(PF)), "inventory": {str(k): v for k, v in book.inventory(c).items()}}
         for i, ((n, _, PF), c) in enumerate(zip(closed_mm, part_codes))], indent=2))

    if not a.group:
        log("\npass 1 done. Choose groups so EVERY group fits the slot budget, e.g.\n"
            f"  python3 scripts/split_painted_3mf.py {src} -o {out} --group HEAD=0 --group BODY=1,2,... "
            "--sweep HEAD=<code> --sweep BODY=<code>")
        pkg.close()
        assert md5_file(src) == md5_before
        return 0

    # ---------------------------------------------------------------- pass 2
    groups = {}
    for spec in a.group:
        name, _, idxs = spec.partition("=")
        ids = [int(x) for x in idxs.split(",") if x.strip()]
        bad = [i for i in ids if not 0 <= i < len(closed_mm)]
        if bad:
            raise SystemExit(f"--group {spec}: no such part(s) {bad}")
        groups[name] = ids
    used = [i for ids in groups.values() for i in ids]
    if len(used) != len(set(used)):
        raise SystemExit("a part is in more than one group")
    missing = sorted(set(range(len(closed_mm))) - set(used))
    if missing:
        log(f"WARNING: parts {missing} are in no group and will NOT be written")
    sweeps = parse_kv(a.sweep, "sweep")
    remaps = parse_kv(a.remap, "remap")
    for k in list(sweeps) + list(remaps):
        if k not in groups:
            raise SystemExit(f"--sweep/--remap names unknown group {k!r}")

    results = []
    for gname, ids in groups.items():
        Vs, Fs, Cs, caps, off = [], [], [], 0, 0
        for i in ids:
            _, CV, CF = closed_mm[i]
            Vs.append(CV)
            Fs.append(CF + off)
            Cs.append(part_codes[i])
            caps += int(part_caps[i].sum())
            off += len(CV)
        V, F, C = np.concatenate(Vs), np.concatenate(Fs), np.concatenate(Cs).astype(object)
        notes = [f"cap faces invented (interior): {caps:,}"]
        if a.drop_detached:
            nb, lab = body_labels(F, len(V))
            keep = np.ones(len(F), bool)
            for b in range(nb):
                sel = lab == b
                e = (V[F[sel].ravel()].max(0) - V[F[sel].ravel()].min(0)).max()
                if e < a.drop_detached:
                    keep &= ~sel
            if not keep.all():
                notes.append(f"dropped {int((~keep).sum()):,} faces in shells < {a.drop_detached} mm")
                F, C = F[keep], C[keep]
        for code in sweeps.get(gname, []):
            st = state_of(code)
            C, n = sweep(V, F, C, book, st)
            notes.append(f"swept {n:,} stray faces of slot {st} {palette[st - 1] if st <= len(palette) else '?'} "
                         f"(code {code}) into their neighbours")
        for spec in remaps.get(gname, []):
            fr, _, to = spec.partition(":")
            sf, stt = state_of(fr), state_of(to)
            m = book.has(C, sf)
            C[m] = encode_state(stt)
            notes.append(f"remapped {int(m.sum()):,} faces slot {sf} -> {stt}")
        inv = book.inventory(C)
        results.append((gname, V, F, C, inv, notes))

    written = []
    if a.single_file:
        cfg = json.loads(pkg.zip.read(PROJECT_SETTINGS))
        meta_root = {k: v for k, v in pkg.model().metadata.items() if k in ("Application", "BambuStudio:3mfVersion")}
        objs = []
        widths = [(apply_T(root_T, V).max(0) - apply_T(root_T, V).min(0))[0] for _, V, *_ in results]
        x = root_T[0, 3] - (sum(widths) + 10 * (len(widths) - 1)) / 2
        for (gname, V, F, C, *_), w in zip(results, widths):
            W = apply_T(root_T, V)
            T = root_T.copy()
            T[:3, 3] += [x - W[:, 0].min(), 0, -W[:, 2].min()]
            objs.append(dict(name=gname, V=V, F=F, codes=C, T=T))
            x += w + 10
        dest = out / f"{tag}_split.3mf"
        write_bambu_project(dest, objs, palette, project_settings=cfg, root_metadata=meta_root)
        written.append(dest)
    else:
        # clone the source project; only the object file (and its face count) changes.
        # Entries are read once: ZipInfo objects must not be reused across archives.
        with zipfile.ZipFile(src) as zin:
            entries = [(i.filename, i.date_time, zin.read(i.filename)) for i in zin.infolist()]
        for gname, V, F, C, *_ in results:
            dest = out / f"{tag}_{gname}.3mf"
            tmp = dest.with_suffix(".tmp")
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
                for name, dt, data in entries:
                    if re.match(r"Metadata/plate_\d+\.gcode", name):
                        continue  # stale slice results
                    if name == obj_entry:
                        data = object_model_xml([(obj_id, V, F, C)]).encode("utf-8")
                    elif name == MODEL_SETTINGS:
                        data = re.sub(rb'face_count="\d+"', f'face_count="{len(F)}"'.encode(), data)
                    zout.writestr(zipfile.ZipInfo(name, dt), data, compress_type=zipfile.ZIP_DEFLATED)
            tmp.replace(dest)
            written.append(dest)
    pkg.close()

    # ---------------------------------------------------------------- report
    from verify_3mf import verify

    log("\nresults:")
    for gname, V, F, C, inv, notes in results:
        r = mesh_report(V, F)
        n = len(inv)
        budget = "" if a.slots is None else (f"  OK within {a.slots} slots" if n <= a.slots else
                                              f"  EXCEEDS {a.slots} slots")
        log(f"  {gname}: {r['faces']:,} faces, bodies={r['bodies']}, watertight={r['watertight']}, "
            f"{n} filament(s){budget}")
        log(f"     inventory: {fmt_inv(inv, palette)}")
        for nt in notes:
            log(f"     {nt}")
        if r["bodies"] > 1:
            log(f"     {r['bodies']} shells: merged members abut on their cut and slice as one mass; "
                "Bambu lists them as separate parts - expected, say so in the handoff")
    ok = True
    for dest in written:
        rr = verify(dest, slots=a.slots)
        rr.print()
        ok &= not rr.failed
    md5_after = md5_file(src)
    log(f"\nsource md5 before {md5_before}  after {md5_after}  -> "
        f"{'UNCHANGED' if md5_before == md5_after else 'CHANGED (!!)'}")
    if a.slots is not None and any(len(r[4]) > a.slots for r in results):
        log("At least one group still exceeds the slot budget. A split only pays off if a HALF drops below the "
            "slot count; if no grouping does it, the honest answer is a palette change (merge two near-identical "
            "filaments and re-colorize).")
    return 0 if ok and md5_before == md5_after else 1


if __name__ == "__main__":
    sys.exit(main())
