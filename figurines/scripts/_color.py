"""Colour helpers shared by the colouring tools.

sRGB <-> CIE Lab (D65), palette parsing, k-means seeding and the palette
"snap" that turns per-vertex RGB into palette slot indices.

The snap carries the knobs documented in WORKFLOW.md section 5.2:

  * colour space   rgb | lab
  * luma weight    down-weights Lab L so hue/chroma decide (grey hair fix)
  * dark-below     hard luminance floor -> darkest slot (always use with lab)
  * black-chroma   darkest slot only accepts vertices with chroma below this
                   (the shadows-go-black fix; EXP-022)
"""

from __future__ import annotations

import re

import numpy as np

# --------------------------------------------------------------------------
# palette parsing / formatting
# --------------------------------------------------------------------------

_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6})(?:[0-9a-fA-F]{2})?$")


def parse_hex(h: str) -> np.ndarray:
    """'#RRGGBB' (or '#RRGGBBAA', alpha ignored) -> uint8[3]."""
    m = _HEX_RE.match(h.strip())
    if not m:
        raise ValueError(f"not a hex colour: {h!r}")
    s = m.group(1)
    return np.array([int(s[i : i + 2], 16) for i in (0, 2, 4)], dtype=np.uint8)


def parse_palette(text: str) -> np.ndarray:
    """'#1B3C9E,#B81E1E,...' -> uint8[N,3]."""
    items = [t for t in re.split(r"[,\s]+", text.strip()) if t]
    if not items:
        raise ValueError("empty palette")
    return np.stack([parse_hex(t) for t in items])


def to_hex(rgb) -> str:
    r, g, b = (int(round(float(c))) for c in np.asarray(rgb)[:3])
    return f"#{r:02X}{g:02X}{b:02X}"


def palette_str(palette: np.ndarray) -> str:
    return ",".join(to_hex(c) for c in palette)


# --------------------------------------------------------------------------
# sRGB <-> Lab (D65)
# --------------------------------------------------------------------------

_M_RGB2XYZ = np.array(
    [
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ]
)
_M_XYZ2RGB = np.linalg.inv(_M_RGB2XYZ)
_WHITE = np.array([0.95047, 1.0, 1.08883])


def srgb_to_lab(rgb) -> np.ndarray:
    """uint8 / 0..255 float sRGB (..., 3) -> Lab float64 (..., 3)."""
    c = np.asarray(rgb, dtype=np.float64)[..., :3] / 255.0
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    xyz = lin @ _M_RGB2XYZ.T / _WHITE
    eps = 216 / 24389
    kappa = 24389 / 27
    f = np.where(xyz > eps, np.cbrt(xyz), (kappa * xyz + 16) / 116)
    L = 116 * f[..., 1] - 16
    a = 500 * (f[..., 0] - f[..., 1])
    b = 200 * (f[..., 1] - f[..., 2])
    return np.stack([L, a, b], axis=-1)


def lab_to_srgb(lab) -> np.ndarray:
    """Lab (..., 3) -> sRGB float 0..255 (..., 3), clipped."""
    lab = np.asarray(lab, dtype=np.float64)
    fy = (lab[..., 0] + 16) / 116
    fx = fy + lab[..., 1] / 500
    fz = fy - lab[..., 2] / 200
    eps = 216 / 24389
    kappa = 24389 / 27

    def finv(t):
        t3 = t**3
        return np.where(t3 > eps, t3, (116 * t - 16) / kappa)

    xyz = np.stack([finv(fx), finv(fy), finv(fz)], axis=-1) * _WHITE
    lin = np.clip(xyz @ _M_XYZ2RGB.T, 0, 1)
    c = np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * lin ** (1 / 2.4) - 0.055)
    return np.clip(c * 255.0, 0, 255)


def chroma(lab: np.ndarray) -> np.ndarray:
    return np.hypot(lab[..., 1], lab[..., 2])


# --------------------------------------------------------------------------
# k-means (palette seeding only)
# --------------------------------------------------------------------------


def kmeans(X: np.ndarray, k: int, iters: int = 30, seed: int = 0) -> np.ndarray:
    """Plain k-means with k-means++ init. Returns centres (k, d)."""
    rng = np.random.default_rng(seed)
    X = np.asarray(X, dtype=np.float64)
    n = len(X)
    if n == 0:
        raise ValueError("k-means on empty input")
    k = min(k, n)
    centres = [X[rng.integers(n)]]
    d2 = ((X - centres[0]) ** 2).sum(1)
    for _ in range(1, k):
        p = d2 / d2.sum() if d2.sum() > 0 else None
        centres.append(X[rng.choice(n, p=p)])
        d2 = np.minimum(d2, ((X - centres[-1]) ** 2).sum(1))
    C = np.stack(centres)
    for _ in range(iters):
        lab = ((X[:, None, :] - C[None]) ** 2).sum(-1).argmin(1)
        newC = np.stack(
            [X[lab == j].mean(0) if np.any(lab == j) else C[j] for j in range(k)]
        )
        if np.allclose(newC, C):
            break
        C = newC
    return C


def kmeans_palette(rgb: np.ndarray, k: int, sample: int = 40000, seed: int = 0):
    """Seed a palette from RGB samples (uint8 (n,3)). Clustered in Lab."""
    rgb = np.asarray(rgb)[:, :3]
    rng = np.random.default_rng(seed)
    if len(rgb) > sample:
        rgb = rgb[rng.choice(len(rgb), sample, replace=False)]
    C = kmeans(srgb_to_lab(rgb), k, seed=seed)
    pal = np.round(lab_to_srgb(C)).astype(np.uint8)
    order = np.argsort(srgb_to_lab(pal)[:, 0])  # dark -> light, stable slots
    return pal[order]


# --------------------------------------------------------------------------
# preflight: Lab-L gap above black (WORKFLOW.md 5.1)
# --------------------------------------------------------------------------


def lightness_gap_report(palette: np.ndarray, warn_gap: float = 30.0):
    """Returns (lines, worst_gap_above_darkest)."""
    lab = srgb_to_lab(palette)
    order = np.argsort(lab[:, 0])
    lines = []
    for rank, i in enumerate(order):
        L, C = lab[i, 0], chroma(lab[i])
        gap = "" if rank == 0 else f"  (+{L - lab[order[rank - 1], 0]:.1f})"
        lines.append(f"  {to_hex(palette[i])}  L={L:5.1f}  C={C:5.1f}{gap}")
    gap = float(lab[order[1], 0] - lab[order[0], 0]) if len(order) > 1 else 0.0
    if gap > warn_gap:
        lines.append(
            f"  WARNING: {gap:.1f} L between the darkest colour and the next. "
            f">{warn_gap:.0f} predicts shadow bleed into the darkest slot - "
            "plan on --black-chroma 8."
        )
    return lines, gap


# --------------------------------------------------------------------------
# the snap
# --------------------------------------------------------------------------


def _features(rgb: np.ndarray, space: str, luma_weight: float) -> np.ndarray:
    if space == "lab":
        f = srgb_to_lab(rgb)
        f[..., 0] *= luma_weight
        return f
    if space == "rgb":
        return np.asarray(rgb, dtype=np.float64)[..., :3]
    raise ValueError(f"unknown colour space {space!r}")


def darkest_index(palette: np.ndarray) -> int:
    return int(np.argmin(srgb_to_lab(palette)[:, 0]))


def snap(
    rgb: np.ndarray,
    palette: np.ndarray,
    space: str = "rgb",
    luma_weight: float = 1.0,
    dark_below: float | None = None,
    black_chroma: float = 0.0,
    chunk: int = 250_000,
) -> np.ndarray:
    """Map colours (n,3) to palette slot indices (n,) int32."""
    rgb = np.asarray(rgb)[:, :3]
    palette = np.asarray(palette)[:, :3]
    K = len(palette)
    P = _features(palette, space, luma_weight)
    dark = darkest_index(palette)
    out = np.empty(len(rgb), dtype=np.int32)
    for s in range(0, len(rgb), chunk):
        c = rgb[s : s + chunk]
        lab = srgb_to_lab(c)
        X = _features(c, space, luma_weight)
        d = ((X[:, None, :] - P[None]) ** 2).sum(-1)  # (m, K)
        idx = d.argmin(1)
        if K > 1:
            d_nodark = d.copy()
            d_nodark[:, dark] = np.inf
            alt = d_nodark.argmin(1)
            forced = np.zeros(len(c), dtype=bool)
            if dark_below is not None:
                forced = lab[:, 0] < dark_below
                idx = np.where(forced, dark, alt)
            if black_chroma > 0:
                gate = (idx == dark) & ~forced & (chroma(lab) >= black_chroma)
                idx = np.where(gate, alt, idx)
        out[s : s + chunk] = idx
    return out
