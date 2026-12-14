"""3MF reading and writing.

Covers the three flavours the pipeline touches:

  * bare colour 3MF   - one 3D/3dmodel.model holding mesh + <build>, colour as
                        <m:colorgroup> + per-triangle p1 (what colorize_3mf.py
                        writes; what Bambu reads as colour)
  * basematerials     - same, colour as core <basematerials> (Bambu shows NO
                        colour for these - kept only for completeness)
  * Bambu project     - 3D/3dmodel.model holds only <components> + <build>;
                        the mesh lives in 3D/Objects/object_N.model with a
                        per-triangle `paint_color` code; filament colours in
                        Metadata/project_settings.config

The reader follows the <build> graph exactly like a slicer does: a file whose
<build> is empty yields *nothing*, however many triangles it contains.  That is
deliberate (WORKFLOW.md 6.2).
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from lxml import etree

from _color import parse_hex, to_hex

NS_CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
NS_MAT = "http://schemas.microsoft.com/3dmanufacturing/material/2015/02"
NS_PROD = "http://schemas.microsoft.com/3dmanufacturing/production/2015/06"
NS_BBS = "http://schemas.bambulab.com/package/2021"
REL_TYPE_MODEL = "http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"
NS_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"

CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
 <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
 <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
 <Default Extension="png" ContentType="image/png"/>
 <Default Extension="config" ContentType="text/xml"/>
</Types>
"""

ROOT_RELS = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>
"""

ROOT_MODEL = "3D/3dmodel.model"
PROJECT_SETTINGS = "Metadata/project_settings.config"
MODEL_SETTINGS = "Metadata/model_settings.config"


def md5_file(path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------
# transforms (3MF is row-vector: p' = [x y z 1] . M(4x3))
# --------------------------------------------------------------------------


def parse_transform(s: str | None) -> np.ndarray:
    T = np.eye(4)
    if not s:
        return T
    m = np.array([float(x) for x in s.split()], dtype=np.float64)
    if m.size != 12:
        raise ValueError(f"bad 3MF transform {s!r}")
    M = m.reshape(4, 3)
    T[:3, :3] = M[:3].T
    T[:3, 3] = M[3]
    return T


def format_transform(T: np.ndarray) -> str:
    M = np.vstack([T[:3, :3].T, T[:3, 3]])
    return " ".join(_num(x) for x in M.ravel())


def _num(x: float) -> str:
    s = f"{x:.6f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def apply_T(T: np.ndarray, V: np.ndarray) -> np.ndarray:
    return V @ T[:3, :3].T + T[:3, 3]


# --------------------------------------------------------------------------
# Bambu paint_color codes  (PrusaSlicer/Bambu TriangleSelector serialisation)
#
# Bitstream per triangle: 2 bits split-side count; if split: 2 bits special
# side, then (splits+1) children recursively; else 2 bits state, and if those
# read 3: 4 more bits holding state-3.  Bits are packed LSB-first into nibbles
# and the hex string is written in REVERSE nibble order.
#   state 1 -> "4", 2 -> "8", 3 -> "0C", 4 -> "1C", 5 -> "2C", ... 18 -> "FC"
# State 0 means "unpainted: use the object's extruder".
# --------------------------------------------------------------------------


def encode_state(state: int) -> str:
    if state == 0:
        return ""
    if not 1 <= state <= 18:
        raise ValueError("paint_color can encode extruders 1..18")
    if state < 3:
        bits = [0, 0, state & 1, (state >> 1) & 1]
    else:
        m = state - 3
        bits = [0, 0, 1, 1] + [(m >> j) & 1 for j in range(4)]
    out = ""
    for i in range(0, len(bits), 4):
        v = sum(b << j for j, b in enumerate(bits[i : i + 4]))
        out = "0123456789ABCDEF"[v] + out
    return out


def decode_code(code: str) -> list[tuple[int, float]]:
    """paint_color string -> [(state, area_fraction), ...] over its leaves."""
    code = (code or "").strip()
    if not code:
        return [(0, 1.0)]
    bits = []
    for ch in reversed(code):
        v = int(ch, 16)
        bits.extend((v >> j) & 1 for j in range(4))
    pos = 0
    leaves: list[tuple[int, float]] = []

    def take(n):
        nonlocal pos
        v = 0
        for j in range(n):
            v |= (bits[pos + j] if pos + j < len(bits) else 0) << j
        pos += n
        return v

    def rec(w):
        split = take(2)
        if split:
            take(2)  # special side
            k = split + 1
            for _ in range(k):
                rec(w / k)
        else:
            st = take(2)
            if st == 3:
                st = 3 + take(4)
            leaves.append((st, w))

    rec(1.0)
    return leaves


def codes_to_states(codes, default_state: int = 1):
    """Per-triangle dominant state (1-based extruder) and the set of all leaf
    states.  Unique strings are decoded once."""
    codes = np.asarray(codes, dtype=object)
    uniq, inv = np.unique(codes.astype(str), return_inverse=True)
    dom = np.empty(len(uniq), dtype=np.int32)
    every: set[int] = set()
    for i, c in enumerate(uniq):
        acc: dict[int, float] = {}
        for st, w in decode_code(c):
            st = st or default_state
            acc[st] = acc.get(st, 0.0) + w
            every.add(st)
        dom[i] = max(acc, key=acc.get)
    return dom[inv.ravel()], every


# --------------------------------------------------------------------------
# reading
# --------------------------------------------------------------------------


@dataclass
class Obj:
    id: str
    type: str = "model"
    name: str = ""
    pid: str | None = None
    pindex: int | None = None
    V: np.ndarray | None = None
    F: np.ndarray | None = None
    tri_pid: list | None = None  # per-triangle pid (str or None)
    tri_p1: np.ndarray | None = None  # per-triangle p1 (-1 = none)
    paint: np.ndarray | None = None  # per-triangle paint_color (object array, "" = none)
    components: list = field(default_factory=list)  # (path|None, objectid, T)


@dataclass
class ModelFile:
    path: str
    objects: dict = field(default_factory=dict)
    colorgroups: dict = field(default_factory=dict)
    basematerials: dict = field(default_factory=dict)
    build: list = field(default_factory=list)  # (path|None, objectid, T)
    has_build: bool = False
    metadata: dict = field(default_factory=dict)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_model(data: bytes, path: str) -> ModelFile:
    mf = ModelFile(path=path)
    cur: Obj | None = None
    verts: list = []
    tris: list = []
    tpid: list = []
    tp1: list = []
    paint: list = []
    group: list | None = None
    group_kind = group_id = None
    in_build = False
    for ev, el in etree.iterparse(io.BytesIO(data), events=("start", "end"), huge_tree=True):
        tag = _local(el.tag)
        if ev == "start":
            if tag == "object":
                cur = Obj(
                    id=el.get("id"),
                    type=el.get("type", "model"),
                    name=el.get("name", ""),
                    pid=el.get("pid"),
                    pindex=int(el.get("pindex")) if el.get("pindex") is not None else None,
                )
                verts, tris, tpid, tp1, paint = [], [], [], [], []
            elif tag in ("colorgroup", "basematerials"):
                group, group_kind, group_id = [], tag, el.get("id")
            elif tag == "build":
                in_build = True
                mf.has_build = True
            continue
        # ---- end events ----
        if tag == "vertex":
            verts.append((el.get("x"), el.get("y"), el.get("z")))
        elif tag == "triangle":
            tris.append((el.get("v1"), el.get("v2"), el.get("v3")))
            tpid.append(el.get("pid"))
            p1 = el.get("p1")
            tp1.append(-1 if p1 is None else int(p1))
            paint.append(el.get("paint_color") or "")
        elif tag == "color" and group is not None:
            group.append(parse_hex(el.get("color")))
        elif tag == "base" and group is not None:
            group.append(parse_hex(el.get("displaycolor", "#808080")))
        elif tag in ("colorgroup", "basematerials"):
            arr = np.stack(group) if group else np.zeros((0, 3), np.uint8)
            (mf.colorgroups if group_kind == "colorgroup" else mf.basematerials)[group_id] = arr
            group = None
        elif tag == "component" and cur is not None:
            cur.components.append(
                (el.get(f"{{{NS_PROD}}}path"), el.get("objectid"), parse_transform(el.get("transform")))
            )
        elif tag == "item" and in_build:
            mf.build.append(
                (el.get(f"{{{NS_PROD}}}path"), el.get("objectid"), parse_transform(el.get("transform")))
            )
        elif tag == "build":
            in_build = False
        elif tag == "metadata" and cur is None:
            mf.metadata[el.get("name")] = el.text or ""
        elif tag == "object" and cur is not None:
            if tris:
                cur.V = np.array(verts, dtype=np.float64)
                cur.F = np.array(tris, dtype=np.int64)
                cur.tri_pid = tpid
                cur.tri_p1 = np.array(tp1, dtype=np.int64)
                cur.paint = np.array(paint, dtype=object)
            mf.objects[cur.id] = cur
            cur = None
        if tag in ("vertex", "triangle", "color", "base", "component", "item"):
            el.clear()
    return mf


class Package:
    """A 3MF zip: entries, parsed model files on demand, Bambu metadata."""

    def __init__(self, path):
        self.path = Path(path)
        self.zip = zipfile.ZipFile(self.path)
        self.names = [i.filename for i in self.zip.infolist()]
        self._models: dict[str, ModelFile] = {}
        self.root_path = self._find_root()

    def _find_root(self) -> str:
        try:
            rels = etree.fromstring(self.zip.read("_rels/.rels"))
            for r in rels:
                if r.get("Type") == REL_TYPE_MODEL:
                    return r.get("Target").lstrip("/")
        except KeyError:
            pass
        return ROOT_MODEL

    def model(self, path: str | None = None) -> ModelFile:
        p = (path or self.root_path).lstrip("/")
        if p not in self._models:
            self._models[p] = parse_model(self.zip.read(p), p)
        return self._models[p]

    def model_paths(self) -> list[str]:
        return [n for n in self.names if n.lower().endswith(".model")]

    def project_palette(self) -> list[str] | None:
        if PROJECT_SETTINGS not in self.names:
            return None
        try:
            cfg = json.loads(self.zip.read(PROJECT_SETTINGS))
        except ValueError:
            return None
        cols = cfg.get("filament_colour")
        return [c[:7].upper() for c in cols] if cols else None

    def object_extruders(self) -> dict[str, int]:
        """Bambu model_settings.config: root object id -> extruder (default 1)."""
        out: dict[str, int] = {}
        if MODEL_SETTINGS not in self.names:
            return out
        try:
            root = etree.fromstring(self.zip.read(MODEL_SETTINGS))
        except etree.XMLSyntaxError:
            return out
        for ob in root.findall("object"):
            for md in ob.findall("metadata"):
                if md.get("key") == "extruder":
                    try:
                        out[ob.get("id")] = int(md.get("value"))
                    except (TypeError, ValueError):
                        pass
        return out

    def is_bambu_project(self) -> bool:
        """True when the root model holds only components (mesh lives in a
        separate object file) - the structure the splitter requires."""
        root = self.model()
        has_mesh_in_root = any(o.F is not None for o in root.objects.values())
        has_components = any(o.components for o in root.objects.values())
        return has_components and not has_mesh_in_root

    def close(self):
        self.zip.close()


@dataclass
class Instance:
    """One mesh placed on the plate by the build graph."""

    V: np.ndarray  # world coords
    F: np.ndarray
    kind: str  # colorgroup | basematerials | paint | none
    slot: np.ndarray  # per-face palette index (0-based) into `palette`
    palette: np.ndarray  # (k,3) uint8
    states: set | None  # paint: every leaf state referenced (1-based)
    obj_path: str
    obj_id: str
    item_index: int


def flatten(pkg: Package) -> list[Instance]:
    """Walk <build> -> components -> meshes, the way a slicer does."""
    root = pkg.model()
    proj_pal = pkg.project_palette()
    extr = pkg.object_extruders()
    out: list[Instance] = []

    def visit(path, oid, T, item_idx, root_oid, depth=0):
        if depth > 16:
            raise ValueError("component nesting too deep (cycle?)")
        mf = pkg.model(path) if path else root
        if oid not in mf.objects:
            raise KeyError(f"object {oid} not found in {mf.path}")
        ob = mf.objects[oid]
        if ob.F is not None and len(ob.F):
            out.append(_instance(mf, ob, T, proj_pal, extr.get(root_oid, 1), item_idx))
        for cpath, coid, cT in ob.components:
            visit(cpath or (path if path else None), coid, T @ cT, item_idx, root_oid, depth + 1)

    for i, (path, oid, T) in enumerate(root.build):
        visit(path, oid, T, i, oid)
    return out


def _instance(mf: ModelFile, ob: Obj, T, proj_pal, default_extruder, item_idx) -> Instance:
    V = apply_T(T, ob.V)
    F = ob.F
    n = len(F)
    has_paint = ob.paint is not None and any(ob.paint)
    if has_paint or proj_pal:
        dom, states = codes_to_states(ob.paint, default_state=default_extruder)
        pal_hex = proj_pal or []
        need = max(states) if states else 1
        if len(pal_hex) < need:
            pal_hex = list(pal_hex) + ["#808080"] * (need - len(pal_hex))
        pal = np.stack([parse_hex(h) for h in pal_hex])
        return Instance(V, F, "paint", dom - 1, pal, states, mf.path, ob.id, item_idx)
    # materials extension / basematerials
    p1 = ob.tri_p1.copy()
    pids = [p if p is not None else ob.pid for p in ob.tri_pid]
    if ob.pindex is not None:
        p1[p1 < 0] = ob.pindex
    pid_set = {p for p in pids if p is not None}
    if len(pid_set) == 1:
        pid = pid_set.pop()
        if pid in mf.colorgroups:
            return Instance(V, F, "colorgroup", p1, mf.colorgroups[pid], None, mf.path, ob.id, item_idx)
        if pid in mf.basematerials:
            return Instance(V, F, "basematerials", p1, mf.basematerials[pid], None, mf.path, ob.id, item_idx)
    elif len(pid_set) > 1:
        # several resource groups: flatten into one palette
        pal, slot, seen = [], np.zeros(n, np.int64), {}
        for i, (pid, k) in enumerate(zip(pids, p1)):
            grp = mf.colorgroups.get(pid) if pid in mf.colorgroups else mf.basematerials.get(pid)
            key = (pid, int(k))
            if key not in seen:
                seen[key] = len(pal)
                pal.append(grp[k] if grp is not None and 0 <= k < len(grp) else np.array([128, 128, 128], np.uint8))
            slot[i] = seen[key]
        return Instance(V, F, "colorgroup", slot, np.stack(pal), None, mf.path, ob.id, item_idx)
    return Instance(
        V, F, "none", np.zeros(n, np.int64), np.array([[200, 200, 200]], np.uint8), None, mf.path, ob.id, item_idx
    )


# --------------------------------------------------------------------------
# writing: bare colour 3MF
# --------------------------------------------------------------------------


def _vertices_xml(V: np.ndarray) -> str:
    return "\n".join(f'<vertex x="{x:.6f}" y="{y:.6f}" z="{z:.6f}"/>' for x, y, z in V.tolist())


def _triangles_p1_xml(F: np.ndarray, p1: np.ndarray) -> str:
    return "\n".join(
        f'<triangle v1="{a}" v2="{b}" v3="{c}" p1="{k}"/>'
        for (a, b, c), k in zip(F.tolist(), p1.tolist())
    )


def _write_zip(path, entries: list[tuple[str, bytes | str]]):
    """Entries are written in the given order; [Content_Types].xml first."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for name, data in entries:
            z.writestr(name, data.encode("utf-8") if isinstance(data, str) else data)
    tmp.replace(path)


def write_color_3mf(
    path,
    V: np.ndarray,
    F: np.ndarray,
    face_slot: np.ndarray,
    palette: np.ndarray,
    encoding: str = "colorgroup",
    name: str = "figure",
    application: str = "figurines/colorize_3mf.py",
):
    """Bare single-object colour 3MF: mesh + <build> in 3D/3dmodel.model."""
    if encoding == "colorgroup":
        res = (
            '<m:colorgroup id="1">\n'
            + "\n".join(f' <m:color color="{to_hex(c)}FF"/>' for c in palette)
            + "\n</m:colorgroup>"
        )
    elif encoding == "basematerials":
        res = (
            '<basematerials id="1">\n'
            + "\n".join(f' <base name="filament{i + 1}" displaycolor="{to_hex(c)}FF"/>' for i, c in enumerate(palette))
            + "\n</basematerials>"
        )
    elif encoding == "none":
        res = ""
    else:
        raise ValueError(f"unknown encoding {encoding!r}")
    if encoding == "none":
        obj_attr = ""
        tris = "\n".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in F.tolist())
    else:
        obj_attr = ' pid="1" pindex="0"'
        tris = _triangles_p1_xml(F, face_slot)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<model unit="millimeter" xml:lang="en-US" xmlns="{NS_CORE}" xmlns:m="{NS_MAT}">\n'
        f' <metadata name="Application">{application}</metadata>\n'
        " <resources>\n"
        f"{res}\n"
        f' <object id="2" type="model" name="{_xml_attr(name)}"{obj_attr}>\n'
        "  <mesh>\n   <vertices>\n"
        f"{_vertices_xml(V)}\n"
        "   </vertices>\n   <triangles>\n"
        f"{tris}\n"
        "   </triangles>\n  </mesh>\n </object>\n"
        " </resources>\n"
        ' <build>\n  <item objectid="2"/>\n </build>\n'
        "</model>\n"
    )
    _write_zip(
        path,
        [("[Content_Types].xml", CONTENT_TYPES), ("_rels/.rels", ROOT_RELS), (ROOT_MODEL, xml)],
    )


def write_obj(path, V: np.ndarray, F: np.ndarray, face_slot: np.ndarray, palette: np.ndarray):
    """OBJ + MTL, faces grouped by palette slot (crispest import in Bambu)."""
    path = Path(path)
    mtl = path.with_suffix(".mtl")
    lines = [f"mtllib {mtl.name}"]
    lines += [f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in V.tolist()]
    for k in range(len(palette)):
        sel = F[face_slot == k] + 1
        if not len(sel):
            continue
        lines.append(f"usemtl filament{k + 1}")
        lines += [f"f {a} {b} {c}" for a, b, c in sel.tolist()]
    path.write_text("\n".join(lines) + "\n")
    m = []
    for k, c in enumerate(palette):
        r, g, b = (np.asarray(c[:3], dtype=np.float64) / 255).tolist()
        m += [f"newmtl filament{k + 1}", f"Kd {r:.6f} {g:.6f} {b:.6f}", "Ka 0 0 0", "Ks 0 0 0", "d 1", "illum 1", ""]
    mtl.write_text("\n".join(m))


def _xml_attr(s: str) -> str:
    return (
        str(s).replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")
    )


# --------------------------------------------------------------------------
# writing: Bambu project (paint_color)
# --------------------------------------------------------------------------

BBS_HEADER = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    f'<model unit="millimeter" xml:lang="en-US" xmlns="{NS_CORE}" '
    f'xmlns:BambuStudio="{NS_BBS}" xmlns:p="{NS_PROD}" requiredextensions="p">\n'
)


def object_model_xml(objects: list[tuple[str, np.ndarray, np.ndarray, np.ndarray]], vertices_xml: dict | None = None) -> str:
    """3D/Objects/object_N.model body.  objects: (id, V, F, codes).
    vertices_xml optionally maps id -> verbatim '<vertex .../>' text."""
    parts = [BBS_HEADER, ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n <resources>\n']
    for oid, V, F, codes in objects:
        vx = (vertices_xml or {}).get(oid) or _vertices_xml(V)
        tri = "\n".join(
            f'<triangle v1="{a}" v2="{b}" v3="{c}" paint_color="{k}"/>' if k else f'<triangle v1="{a}" v2="{b}" v3="{c}"/>'
            for (a, b, c), k in zip(F.tolist(), codes.tolist())
        )
        parts.append(
            f'  <object id="{oid}" type="model">\n   <mesh>\n    <vertices>\n{vx}\n    </vertices>\n'
            f"    <triangles>\n{tri}\n    </triangles>\n   </mesh>\n  </object>\n"
        )
    parts.append(" </resources>\n <build/>\n</model>\n")
    return "".join(parts)


def default_project_settings(palette_hex: list[str]) -> dict:
    """Best-effort minimal Bambu project settings.  Bambu fills anything absent
    from its defaults; for production pass --template <a project saved by Bambu
    Studio for your printer> so printer/process presets are exact."""
    n = len(palette_hex)
    return {
        "from": "project",
        "name": "project_settings",
        "printer_settings_id": "Bambu Lab X1 Carbon 0.4 nozzle",
        "printer_model": "Bambu Lab X1 Carbon",
        "print_settings_id": "0.20mm Standard @BBL X1C",
        "filament_colour": [h.upper() for h in palette_hex],
        "filament_type": ["PLA"] * n,
        "filament_settings_id": ["Bambu PLA Basic @BBL X1C"] * n,
        "nozzle_diameter": ["0.4"],
        "printable_area": ["0x0", "256x0", "256x256", "0x256"],
        "printable_height": "250",
    }


def resize_project_settings(cfg: dict, palette_hex: list[str]) -> dict:
    """Set filament_colour and resize every other per-filament array to match
    (repeating the last entry)."""
    cfg = json.loads(json.dumps(cfg))
    old_n = len(cfg.get("filament_colour") or [])
    n = len(palette_hex)
    for k, v in list(cfg.items()):
        if isinstance(v, list) and old_n and len(v) == old_n and k != "filament_colour":
            cfg[k] = (v + [v[-1]] * n)[:n]
    cfg["filament_colour"] = [h.upper() for h in palette_hex]
    return cfg


def model_settings_xml(objects: list[dict]) -> str:
    """objects: dict(id, part_id, name, faces, T(4x4), extruder)."""
    out = ['<?xml version="1.0" encoding="UTF-8"?>\n<config>\n']
    for o in objects:
        out.append(
            f'  <object id="{o["id"]}">\n'
            f'    <metadata key="name" value="{_xml_attr(o["name"])}"/>\n'
            f'    <metadata key="extruder" value="{o.get("extruder", 1)}"/>\n'
            f'    <part id="{o["part_id"]}" subtype="normal_part">\n'
            f'      <metadata key="name" value="{_xml_attr(o["name"])}"/>\n'
            '      <metadata key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>\n'
            f'      <mesh_stat face_count="{o["faces"]}" edges_fixed="0" degenerate_facets="0" '
            'facets_removed="0" facets_reversed="0" backwards_edges="0"/>\n'
            "    </part>\n  </object>\n"
        )
    out.append('  <plate>\n    <metadata key="plater_id" value="1"/>\n'
               '    <metadata key="plater_name" value=""/>\n    <metadata key="locked" value="false"/>\n')
    for i, o in enumerate(objects):
        out.append(
            "    <model_instance>\n"
            f'      <metadata key="object_id" value="{o["id"]}"/>\n'
            '      <metadata key="instance_id" value="0"/>\n'
            f'      <metadata key="identify_id" value="{100 + i}"/>\n'
            "    </model_instance>\n"
        )
    out.append("  </plate>\n  <assemble>\n")
    for o in objects:
        out.append(
            f'   <assemble_item object_id="{o["id"]}" instance_id="0" '
            f'transform="{format_transform(o["T"])}" offset="0 0 0" />\n'
        )
    out.append("  </assemble>\n</config>\n")
    return "".join(out)


def write_bambu_project(
    path,
    objects: list[dict],
    palette_hex: list[str],
    project_settings: dict | None = None,
    root_metadata: dict | None = None,
    extra_entries: list[tuple[str, bytes]] | None = None,
):
    """Write a Bambu-structured project.

    objects: list of dict(name, V, F, codes (str per face), T (4x4 build
    transform), vertices_xml (optional verbatim))
    Mesh i goes to 3D/Objects/object_{i+1}.model as object id i+1; the root
    model gets one wrapper object per mesh plus one <build> item each.
    """
    n = len(objects)
    rels, root_objs, build, ms = [], [], [], []
    obj_entries = []
    for i, o in enumerate(objects):
        mesh_id, wrap_id = 1, n + i + 1
        opath = f"3D/Objects/object_{i + 1}.model"
        vx = {str(mesh_id): o.get("vertices_xml")} if o.get("vertices_xml") else None
        obj_entries.append((opath, object_model_xml([(str(mesh_id), o["V"], o["F"], np.asarray(o["codes"], dtype=object))], vx)))
        rels.append(f' <Relationship Target="/{opath}" Id="rel-{i + 1}" Type="{REL_TYPE_MODEL}"/>')
        root_objs.append(
            f'  <object id="{wrap_id}" type="model">\n   <components>\n'
            f'    <component p:path="/{opath}" objectid="{mesh_id}" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>\n'
            "   </components>\n  </object>\n"
        )
        build.append(f'  <item objectid="{wrap_id}" transform="{format_transform(o["T"])}" printable="1"/>\n')
        ms.append(dict(id=wrap_id, part_id=mesh_id, name=o["name"], faces=len(o["F"]), T=o["T"]))
    meta = {"Application": "figurines", "BambuStudio:3mfVersion": "1"}
    meta.update(root_metadata or {})
    meta_xml = "".join(f' <metadata name="{_xml_attr(k)}">{_xml_attr(v)}</metadata>\n' for k, v in meta.items())
    root = (
        BBS_HEADER + meta_xml + " <resources>\n" + "".join(root_objs) + " </resources>\n <build>\n"
        + "".join(build) + " </build>\n</model>\n"
    )
    model_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<Relationships xmlns="{NS_RELS}">\n' + "\n".join(rels) + "\n</Relationships>\n"
    )
    cfg = project_settings if project_settings is not None else default_project_settings(palette_hex)
    entries = [
        ("[Content_Types].xml", CONTENT_TYPES),
        ("_rels/.rels", ROOT_RELS),
        (ROOT_MODEL, root),
        ("3D/_rels/3dmodel.model.rels", model_rels),
        *obj_entries,
        (PROJECT_SETTINGS, json.dumps(cfg, indent=4)),
        (MODEL_SETTINGS, model_settings_xml(ms)),
    ]
    entries += extra_entries or []
    _write_zip(path, entries)


def place_on_plate(V: np.ndarray, T: np.ndarray, center=(128.0, 128.0)) -> np.ndarray:
    """Return a build transform = translate @ T that centres the transformed
    mesh on the plate in X/Y and sits it on Z=0."""
    W = apply_T(T, V)
    lo, hi = W.min(0), W.max(0)
    S = np.eye(4)
    S[:3, 3] = [center[0] - (lo[0] + hi[0]) / 2, center[1] - (lo[1] + hi[1]) / 2, -lo[2]]
    return S @ T


def extract_vertices_xml(model_bytes: bytes, object_id: str) -> str | None:
    """The verbatim <vertex/> run of one object (geometry copied byte-exact)."""
    text = model_bytes.decode("utf-8")
    m = re.search(r'<object\b[^>]*\bid="%s"[^>]*>' % re.escape(object_id), text)
    if not m:
        return None
    a = text.find("<vertices>", m.end())
    b = text.find("</vertices>", a)
    if a < 0 or b < 0:
        return None
    return text[a + len("<vertices>") : b].strip("\n")
