"""Mesh helpers: textured-GLB sampling, up-axis handling, normalisation,
face adjacency and shell counting.

All arrays are plain numpy: vertices float64 (n,3), faces int64 (m,3).
"""

from __future__ import annotations

import itertools
from pathlib import Path

import numpy as np
import trimesh
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree
from trimesh.visual.color import uv_to_interpolated_color

# --------------------------------------------------------------------------
# loading
# --------------------------------------------------------------------------


def _iter_scene_meshes(obj):
    """Yield (Trimesh, 4x4 world transform) for a Trimesh or Scene."""
    if isinstance(obj, trimesh.Trimesh):
        yield obj, np.eye(4)
        return
    if isinstance(obj, trimesh.Scene):
        for node in obj.graph.nodes_geometry:
            tf, gname = obj.graph[node]
            g = obj.geometry[gname]
            if isinstance(g, trimesh.Trimesh) and len(g.faces):
                yield g, np.asarray(tf, dtype=np.float64)
        return
    raise TypeError(f"unsupported geometry type {type(obj).__name__}")


def _vertex_rgb(mesh: trimesh.Trimesh) -> np.ndarray:
    """Per-vertex RGB uint8 from texture (bilinear) or vertex colours."""
    vis = mesh.visual
    n = len(mesh.vertices)
    if isinstance(vis, trimesh.visual.TextureVisuals) and vis.uv is not None:
        mat = vis.material
        img = getattr(mat, "baseColorTexture", None) or getattr(mat, "image", None)
        if img is not None:
            col = uv_to_interpolated_color(vis.uv, img)[:, :3].astype(np.float64)
            factor = getattr(mat, "baseColorFactor", None)
            if factor is not None:
                col *= np.asarray(factor, dtype=np.float64)[:3] / 255.0
            return np.clip(np.round(col), 0, 255).astype(np.uint8)
        factor = getattr(mat, "baseColorFactor", None)
        if factor is not None:
            return np.tile(np.asarray(factor)[:3].astype(np.uint8), (n, 1))
    if isinstance(vis, trimesh.visual.ColorVisuals) and vis.kind == "vertex":
        return np.asarray(vis.vertex_colors)[:, :3].astype(np.uint8)
    if isinstance(vis, trimesh.visual.ColorVisuals) and vis.kind == "face":
        # spread face colours to vertices (last write wins; good enough)
        out = np.zeros((n, 3), dtype=np.uint8)
        out[mesh.faces.ravel()] = np.repeat(vis.face_colors[:, :3], 3, axis=0)
        return out
    raise ValueError(
        "mesh has no texture or vertex colours - is this the *_textured.glb "
        "from gen_textured_for_color.py (texture=True)?"
    )


def load_colored(path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Load a textured GLB (or any coloured mesh): vertices, faces, vertex RGB."""
    obj = trimesh.load(str(path), process=False)
    Vs, Fs, Cs, off = [], [], [], 0
    for m, tf in _iter_scene_meshes(obj):
        v = trimesh.transform_points(np.asarray(m.vertices, dtype=np.float64), tf)
        Vs.append(v)
        Fs.append(np.asarray(m.faces, dtype=np.int64) + off)
        Cs.append(_vertex_rgb(m))
        off += len(v)
    if not Vs:
        raise ValueError(f"{path}: no triangle geometry")
    return np.concatenate(Vs), np.concatenate(Fs), np.concatenate(Cs)


def load_geometry(path) -> tuple[np.ndarray, np.ndarray]:
    """Load a mesh as authored (process=False), build transforms applied."""
    obj = trimesh.load(str(path), process=False)
    Vs, Fs, off = [], [], 0
    for m, tf in _iter_scene_meshes(obj):
        v = trimesh.transform_points(np.asarray(m.vertices, dtype=np.float64), tf)
        Vs.append(v)
        Fs.append(np.asarray(m.faces, dtype=np.int64) + off)
        off += len(v)
    if not Vs:
        raise ValueError(f"{path}: no triangle geometry")
    return np.concatenate(Vs), np.concatenate(Fs)


# --------------------------------------------------------------------------
# orientation and normalisation
# --------------------------------------------------------------------------

# rotations taking the named axis to +Z (proper rotations, det = +1)
UP_ROTATIONS = {
    "z": np.eye(3),
    # glTF Y-up -> Z-up: +90 deg about X.  (x, y, z) -> (x, -z, y)
    # glTF front (+Z) ends up facing -Y, which is the slicer's front.
    "y": np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], dtype=np.float64),
    # X-up -> Z-up: cyclic permutation (x, y, z) -> (y, z, x)
    "x": np.array([[0, 1, 0], [0, 0, 1], [1, 0, 0]], dtype=np.float64),
}


def default_up_for(path) -> str:
    """Format convention: glTF/GLB is Y-up, 3MF/STL/OBJ-from-slicers are Z-up."""
    return "y" if Path(path).suffix.lower() in (".glb", ".gltf") else "z"


def all_rotations() -> list[np.ndarray]:
    """The 24 proper axis-aligned rotations."""
    out = []
    for perm in itertools.permutations(range(3)):
        for signs in itertools.product((1, -1), repeat=3):
            R = np.zeros((3, 3))
            for r, (c, s) in enumerate(zip(perm, signs)):
                R[r, c] = s
            if np.linalg.det(R) > 0:
                out.append(R)
    return out


def normalise(V: np.ndarray, height: float) -> tuple[np.ndarray, dict]:
    """Scale so the Z extent == height, centre X/Y on the bbox centre, floor Z=0."""
    lo, hi = V.min(0), V.max(0)
    ext = hi - lo
    if ext[2] <= 0:
        raise ValueError("mesh has zero Z extent")
    s = height / ext[2]
    W = (V - lo) * s
    W[:, 0] -= ext[0] * s / 2
    W[:, 1] -= ext[1] * s / 2
    return W, {"scale": s, "lo": lo, "ext": ext}


def orient_and_normalise(V, up: str, height: float):
    R = UP_ROTATIONS[up]
    W, info = normalise(V @ R.T, height)
    info["R"] = R
    return W, info


def align_to_reference(
    V: np.ndarray,
    ref: np.ndarray,
    height: float,
    preferred: str,
    sample: int = 6000,
    seed: int = 0,
):
    """Pick the axis-aligned rotation of V that best matches `ref`
    (already oriented + normalised), by symmetric mean nearest distance on a
    sample.  The format-convention orientation wins unless another rotation is
    clearly (2x) better.  Returns (normalised V, rotation, score_mm, report)."""
    rng = np.random.default_rng(seed)
    rs = ref[rng.choice(len(ref), min(sample, len(ref)), replace=False)]
    ref_tree = cKDTree(ref)
    pref_R = UP_ROTATIONS[preferred]
    scored = []
    for R in all_rotations():
        W, _ = normalise(V @ R.T, height)
        ws = W[rng.choice(len(W), min(sample, len(W)), replace=False)]
        d1 = ref_tree.query(ws)[0].mean()
        d2 = cKDTree(W).query(rs)[0].mean()
        scored.append(((d1 + d2) / 2, R, W))
    pref = next(s for s in scored if np.allclose(s[1], pref_R))
    best = min(scored, key=lambda s: s[0])
    chosen = pref if pref[0] <= 2 * best[0] + 1e-3 else best
    report = (
        f"geometry orientation: format default score {pref[0]:.3f} mm, "
        f"best of 24 rotations {best[0]:.3f} mm -> using "
        f"{'format default' if chosen is pref else 'best rotation'}"
    )
    return chosen[2], chosen[1], chosen[0], report


# --------------------------------------------------------------------------
# topology
# --------------------------------------------------------------------------


def weld_index(V: np.ndarray, decimals: int = 6) -> np.ndarray:
    """Map each vertex to a canonical id by rounded position (for adjacency on
    meshes whose vertices are split at seams)."""
    key = np.round(V, decimals)
    _, inv = np.unique(key, axis=0, return_inverse=True)
    return inv.ravel()


def face_adjacency(F: np.ndarray, V: np.ndarray | None = None) -> np.ndarray:
    """(k,2) pairs of faces sharing an edge.  If V is given, vertices are welded
    by position first, so seams do not break adjacency."""
    Fw = weld_index(V)[F] if V is not None else F
    e = np.sort(Fw[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
    fid = np.repeat(np.arange(len(F)), 3)
    order = np.lexsort((e[:, 1], e[:, 0]))
    e, fid = e[order], fid[order]
    same = np.all(e[1:] == e[:-1], axis=1)
    pairs = np.stack([fid[:-1][same], fid[1:][same]], axis=1)
    return pairs[pairs[:, 0] != pairs[:, 1]]


def edge_valence(F: np.ndarray) -> dict:
    """Counts of edges by how many faces use them.  1 = open, 2 = manifold."""
    e = np.sort(F[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
    _, counts = np.unique(e, axis=0, return_counts=True)
    vals, n = np.unique(counts, return_counts=True)
    return {int(a): int(b) for a, b in zip(vals, n)}


def body_labels(F: np.ndarray, n_vertices: int) -> tuple[int, np.ndarray]:
    """Connected components of faces (sharing a vertex index).  Returns
    (count, per-face label)."""
    if len(F) == 0:
        return 0, np.zeros(0, dtype=np.int64)
    rows = np.repeat(np.arange(len(F)), 3)
    cols = F.ravel()
    A = coo_matrix(
        (np.ones(len(rows), dtype=np.int8), (rows, cols)),
        shape=(len(F), n_vertices),
    ).tocsr()
    # face-vertex bipartite graph -> components over vertices
    n, vlab = connected_components(A.T @ A, directed=False)
    flab = vlab[F[:, 0]]
    # relabel to only components that own faces
    uniq, flab = np.unique(flab, return_inverse=True)
    return len(uniq), flab


def mesh_report(V: np.ndarray, F: np.ndarray) -> dict:
    val = edge_valence(F)
    nb, _ = body_labels(F, len(V))
    ext = V.max(0) - V.min(0) if len(V) else np.zeros(3)
    open_edges = val.get(1, 0)
    nonmanifold = sum(c for k, c in val.items() if k > 2)
    return {
        "faces": int(len(F)),
        "vertices": int(len(V)),
        "extents": ext,
        "watertight": open_edges == 0 and nonmanifold == 0 and len(F) > 0,
        "open_edges": int(open_edges),
        "nonmanifold_edges": int(nonmanifold),
        "bodies": int(nb),
        "valence": val,
    }


def fmt_extents(ext) -> str:
    return f"{ext[0]:.1f} x {ext[1]:.1f} x {ext[2]:.1f} mm (W x D x H)"
