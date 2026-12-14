"""Shared machinery for the two Tripo-segmentation tools
(segment_paint_3mf.py, split_painted_3mf.py).

Traps handled here (WORKFLOW.md 5.3 / 7.7):
  * scene.geometry returns parts in LOCAL frames - scene.graph transforms are
    applied to every part.
  * Tripo returns parts renormalised (unit box); the map back to mm is ONE
    global affine for all parts.  Per-part fitting would inflate each part to
    the whole model (tell: every part reports the full z-range and a ~17 mm
    match error).  Skipping the map collapses every part near the origin and
    the label map silently degrades to nearest-neighbour everywhere.
  * The health check is the match error: it must read 0.000 mm mean and max.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import trimesh
from scipy.spatial import cKDTree

from _mesh import UP_ROTATIONS, all_rotations
from _tripo_mcp import Download, NeedsTripo, Step, abspath, find_download, mentions

ZUP_TO_YUP = UP_ROTATIONS["y"].T  # inverse rotation


def mesh_key(V: np.ndarray, F: np.ndarray, extra: str = "") -> str:
    h = hashlib.md5()
    h.update(np.ascontiguousarray(np.round(V, 5)).tobytes())
    h.update(np.ascontiguousarray(F.astype(np.int64)).tobytes())
    h.update(extra.encode())
    return h.hexdigest()[:12]


def export_upload_glb(V: np.ndarray, F: np.ndarray, path: Path):
    """Our meshes are Z-up mm; Tripo expects glTF (Y-up)."""
    m = trimesh.Trimesh(V @ ZUP_TO_YUP.T, F, process=False)
    m.export(path)


def segment(V, F, cache: Path, granularity: str, tag: str) -> Download:
    """The Tripo segmentation of (V, F), from its tripo_download folder in
    `cache`.  Missing -> exports the upload GLB and raises NeedsTripo with the
    one MCP step (tripo_segment on that local file; the MCP uploads it).
    Keyed by a hash of the mesh + granularity, so re-runs are free."""
    cache.mkdir(parents=True, exist_ok=True)
    key = mesh_key(V, F, granularity)
    d = cache / f"{tag}_{key}_seg_{granularity}"
    dl = find_download(d, "glb")
    if dl:
        print(f"segmentation: {d.name} (task {dl.task_id})")
        return dl
    up = cache / f"{tag}_{key}_input.glb"
    if not up.exists():
        export_upload_glb(V, F, up)
    raise NeedsTripo(f"{tag} segmentation ({granularity})", [
        Step("segment", "tripo_segment", {"input": abspath(up), "segmentation_granularity": granularity}, d,
             "input is a local GLB exported from the mesh (Y-up); the MCP uploads it")])


def quick_cap(seg: Download, cache: Path, tag: str) -> Download:
    """Close the segmented parts: tripo_mesh_complete completion_mode=quick_cap
    on the segment task.  Never ai_completion (EXP-018: resamples the whole
    surface and still does not close the parts)."""
    d = cache / f"{tag}_{seg.task_id[:12]}_quickcap"
    dl = find_download(d, "glb")
    if dl:
        if mentions(dl.task, seg.task_id) is False:
            raise SystemExit(f"{d}: quick_cap was run on a different task than segment {seg.task_id}; "
                             f"delete {d} and redo it")
        print(f"quick_cap: {d.name} (task {dl.task_id})")
        return dl
    raise NeedsTripo(f"{tag} quick_cap", [
        Step("quick_cap", "tripo_mesh_complete", {"task_id": seg.task_id, "completion_mode": "quick_cap"}, d,
             "quick_cap only - never ai_completion")])


def load_parts(glb: Path) -> list[tuple[str, np.ndarray, np.ndarray]]:
    """(name, V, F) per part, scene.graph transforms APPLIED (world frame of
    the GLB), in the GLB's own (Y-up) axes.  Sorted largest-first."""
    sc = trimesh.load(str(glb), process=False)
    parts = []
    if isinstance(sc, trimesh.Trimesh):
        parts.append(("part_0", np.asarray(sc.vertices, float), np.asarray(sc.faces, np.int64)))
    else:
        for node in sc.graph.nodes_geometry:
            T, gname = sc.graph[node]
            g = sc.geometry[gname]
            if not isinstance(g, trimesh.Trimesh) or not len(g.faces):
                continue
            V = trimesh.transform_points(np.asarray(g.vertices, float), T)
            parts.append((str(node), V, np.asarray(g.faces, np.int64)))
    parts.sort(key=lambda p: -len(p[2]))
    return parts


def make_transform(parts, source_V: np.ndarray, task_output: dict | None = None):
    """ONE global map from the GLB part space to the source mesh (Z-up mm).
    Uses Tripo's normalize_scale/normalize_translation when both are present
    (tripo_download's task.json keeps only normalize_scale, so via the MCP
    this is normally the bbox fit)
    (normalized = original * s + t, in the uploaded Y-up frame); otherwise a
    bounding-box fit of the UNION of parts.  Falls back to searching the 24
    axis rotations if the result does not match.  Returns (fn, report)."""
    allP = np.concatenate([p[1] for p in parts])
    tree = cKDTree(source_V)
    rng = np.random.default_rng(0)
    probe = allP[rng.choice(len(allP), min(20000, len(allP)), replace=False)]

    def bbox_fit(R):
        qlo, qhi = (allP @ R.T).min(0), (allP @ R.T).max(0)
        slo, shi = source_V.min(0), source_V.max(0)
        s = (shi - slo).max() / max((qhi - qlo).max(), 1e-12)
        t = (slo + shi) / 2 - s * (qlo + qhi) / 2
        return lambda X, R=R, s=s, t=t: (X @ R.T) * s + t

    candidates = []
    out = task_output or {}
    if out.get("normalize_scale") is not None and out.get("normalize_translation") is not None:
        s = float(out["normalize_scale"])
        t = np.asarray(out["normalize_translation"], float)
        Ry = UP_ROTATIONS["y"]
        candidates.append(("tripo normalize values", lambda X, s=s, t=t: ((X - t) / s) @ Ry.T))
    candidates.append(("bbox fit, Y-up->Z-up", bbox_fit(UP_ROTATIONS["y"])))
    candidates.append(("bbox fit, as-is", bbox_fit(np.eye(3))))

    def score(fn):
        return float(tree.query(fn(probe))[0].mean())

    scored = [(score(fn), name, fn) for name, fn in candidates]
    # Tripo's own normalisation values are exact by definition: prefer them
    best = scored[0] if scored[0][0] < 1e-3 else min(scored, key=lambda s: s[0])
    if best[0] > 1e-3:
        for R in all_rotations():
            fn = bbox_fit(R)
            scored.append((score(fn), "bbox fit, rotation search", fn))
        best = min(scored, key=lambda s: s[0])
    report = f"part->mm map: {best[1]} (probe mean error {best[0]:.4f} mm)"
    return best[2], report


def match_error(parts_mm, source_V):
    tree = cKDTree(source_V)
    d = np.concatenate([tree.query(V)[0] for _, V, _ in parts_mm])
    # GLB stores float32: ~1e-5 mm resolution on a 150 mm model
    return float(d.mean()), float(d.max()), float((d < 1e-4).mean())


def label_source_faces(V, F, parts_mm, tol: float):
    """Per source face: the part whose face centroid is nearest.  Returns
    (labels, unclaimed fraction) where unclaimed = nearest part face farther
    than `tol` (those still get the nearest part)."""
    cent = []
    owner = []
    for i, (_, PV, PF) in enumerate(parts_mm):
        cent.append(PV[PF].mean(1))
        owner.append(np.full(len(PF), i))
    tree = cKDTree(np.concatenate(cent))
    owner = np.concatenate(owner)
    d, idx = tree.query(V[F].mean(1))
    return owner[idx], float((d > tol).mean())


def z_range(V):
    return float(V[:, 2].min()), float(V[:, 2].max())
