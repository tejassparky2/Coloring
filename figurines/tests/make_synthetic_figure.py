#!/usr/bin/env python3
"""Build a synthetic stand-in for Tripo's two outputs, so the local half of the
pipeline (Stages 4-6 minus the Tripo calls) can be exercised offline:

  <out>/<name>_textured.glb   Y-up, unit-ish scale, textured, with BAKED
                              multiplicative shading (like Tripo's AO) - dark
                              creases on a teal shirt, a hairline fringe
  <out>/<name>_geometry.3mf   the same surface, Z-up, in mm at a different
                              scale, grey (like convert_model's output)

The figure is a deformed icosphere: head, neck, torso, skirt.  Texture
regions: black hair, skin face, teal shirt, gold belt, white trim.
"""

import argparse
from pathlib import Path

import numpy as np
import trimesh
from PIL import Image

HAIR = (22, 18, 16)
SKIN = (226, 176, 136)
SHIRT = (44, 139, 133)
GOLD = (216, 160, 40)
WHITE = (240, 236, 226)


def figure_mesh(subdiv: int) -> trimesh.Trimesh:
    m = trimesh.creation.icosphere(subdivisions=subdiv)
    v = m.vertices.copy()
    t = (v[:, 2] + 1) / 2  # 0 bottom .. 1 top
    # radius profile along height: skirt flare, waist, chest, neck, head
    prof = np.interp(t, [0, 0.05, 0.3, 0.45, 0.6, 0.66, 0.70, 0.85, 1.0],
                     [0.0, 0.55, 0.42, 0.30, 0.34, 0.14, 0.24, 0.30, 0.0])
    r = np.linalg.norm(v[:, :2], axis=1)
    scale = np.where(r > 1e-9, prof / np.maximum(r, 1e-9) * np.sqrt(np.clip(1 - v[:, 2] ** 2, 0, 1)), 0)
    v[:, 0] *= scale
    v[:, 1] *= scale * 0.85
    v[:, 2] = t * 2.2
    return trimesh.Trimesh(v, m.faces, process=False)


def texture_for(m: trimesh.Trimesh, size=1024):
    """UV = (angle, height); paint regions + baked shading into an image."""
    v = m.vertices
    h = v[:, 2] / v[:, 2].max()
    ang = (np.arctan2(v[:, 1], v[:, 0]) / (2 * np.pi)) % 1.0
    uv = np.stack([ang, h], axis=1)
    H = W = size
    yy, xx = np.mgrid[0:H, 0:W]
    U = (xx + 0.5) / W
    T = 1 - (yy + 0.5) / H  # uv v=1 at top row
    img = np.zeros((H, W, 3))
    img[:] = SHIRT
    front = np.abs(((U - 0.75 + 0.5) % 1.0) - 0.5) < 0.22  # -Y side is the face
    img[T > 0.70] = HAIR
    img[(T > 0.70) & (T < 0.90) & front] = SKIN
    img[(T > 0.62) & (T <= 0.70)] = SKIN  # neck
    img[(T > 0.42) & (T < 0.47)] = GOLD  # belt
    img[(T > 0.04) & (T < 0.075)] = WHITE  # hem trim
    # a thin light fringe along the hairline (glossy rim, 1-2 texels)
    fringe = (np.abs(T - 0.90) < 0.004) & front
    img[fringe] = WHITE
    # baked multiplicative AO: creases under the chin, at the waist, skirt folds
    ao = np.ones((H, W))
    ao *= 1 - 0.75 * np.exp(-((T - 0.63) / 0.03) ** 2)  # under chin
    ao *= 1 - 0.70 * np.exp(-((T - 0.33) / 0.025) ** 2)  # waist crease
    ao *= 1 - 0.55 * (0.5 + 0.5 * np.cos(U * 2 * np.pi * 9)) * (T < 0.30) * (T > 0.06)  # folds
    img *= ao[..., None]
    return uv, Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--name", default="synth")
    ap.add_argument("--subdiv", type=int, default=6)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    m = figure_mesh(a.subdiv)
    uv, img = texture_for(m)

    # GLB: Y-up (glTF), ~1 unit tall, textured
    zup_to_yup = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], dtype=float)
    vg = (m.vertices / m.vertices[:, 2].max()) @ zup_to_yup.T
    mat = trimesh.visual.material.PBRMaterial(baseColorTexture=img, metallicFactor=0.0, roughnessFactor=1.0)
    g = trimesh.Trimesh(vg, m.faces, visual=trimesh.visual.TextureVisuals(uv=uv, material=mat), process=False)
    g.export(out / f"{a.name}_textured.glb")

    # 3MF: Z-up, mm, different scale, grey
    geo = trimesh.Trimesh(m.vertices * 41.7 + [3, -2, 5], m.faces, process=False)
    geo.export(out / f"{a.name}_geometry.3mf")
    print(f"wrote {out / (a.name + '_textured.glb')} and {out / (a.name + '_geometry.3mf')}: "
          f"{len(m.faces):,} faces, watertight={geo.is_watertight}")


if __name__ == "__main__":
    main()
