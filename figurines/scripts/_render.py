"""A small, exact z-buffer rasteriser in numpy.

Every pixel centre is tested against every triangle whose bounding box covers
it, and the nearest one wins.  There is no point splatting and no approximate
occlusion: back geometry can never punch through a front surface.  That is the
whole point - see WORKFLOW.md 6.1 (the --preview trap).
"""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw, ImageFont

BG = (236, 236, 236)


def _rot_z(deg: float) -> np.ndarray:
    a = np.radians(deg)
    c, s = np.cos(a), np.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]], dtype=np.float64)


def rasterize(xy: np.ndarray, depth: np.ndarray, W: int, H: int, max_cells: int = 6_000_000):
    """xy: (n,3,2) pixel coords (x right, y down); depth: (n,3) smaller = nearer.
    Returns face id per pixel (H*W,) with -1 for background."""
    n = len(xy)
    zbuf = np.full(W * H, np.inf)
    fid = np.full(W * H, -1, dtype=np.int64)
    if n == 0:
        return fid
    x0, x1, x2 = xy[:, 0, 0], xy[:, 1, 0], xy[:, 2, 0]
    y0, y1, y2 = xy[:, 0, 1], xy[:, 1, 1], xy[:, 2, 1]
    area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
    ok = np.abs(area) > 1e-12
    # pixel-centre bounding boxes
    bx0 = np.clip(np.ceil(np.minimum(np.minimum(x0, x1), x2) - 0.5), 0, W).astype(np.int64)
    bx1 = np.clip(np.floor(np.maximum(np.maximum(x0, x1), x2) - 0.5), -1, W - 1).astype(np.int64)
    by0 = np.clip(np.ceil(np.minimum(np.minimum(y0, y1), y2) - 0.5), 0, H).astype(np.int64)
    by1 = np.clip(np.floor(np.maximum(np.maximum(y0, y1), y2) - 0.5), -1, H - 1).astype(np.int64)
    bw = bx1 - bx0 + 1
    bh = by1 - by0 + 1
    ok &= (bw > 0) & (bh > 0)
    size = np.maximum(bw, bh)
    lo = 0
    s = 1
    while True:
        sel = np.nonzero(ok & (size > lo) & (size <= s))[0]
        if len(sel):
            step = max(1, max_cells // (s * s))
            for c in range(0, len(sel), step):
                idx = sel[c : c + step]
                gx = bx0[idx, None, None] + np.arange(s)[None, None, :]
                gy = by0[idx, None, None] + np.arange(s)[None, :, None]
                px = gx + 0.5
                py = gy + 0.5
                X0, Y0 = x0[idx, None, None], y0[idx, None, None]
                X1, Y1 = x1[idx, None, None], y1[idx, None, None]
                X2, Y2 = x2[idx, None, None], y2[idx, None, None]
                A = area[idx, None, None]
                w0 = ((X1 - px) * (Y2 - py) - (X2 - px) * (Y1 - py)) / A
                w1 = ((X2 - px) * (Y0 - py) - (X0 - px) * (Y2 - py)) / A
                w2 = 1.0 - w0 - w1
                eps = -1e-9
                inside = (w0 >= eps) & (w1 >= eps) & (w2 >= eps)
                inside &= (gx <= bx1[idx, None, None]) & (gy <= by1[idx, None, None])
                d = depth[idx]
                z = w0 * d[:, 0, None, None] + w1 * d[:, 1, None, None] + w2 * d[:, 2, None, None]
                m = np.nonzero(inside)
                if not len(m[0]):
                    continue
                pix = (gy[m[0], m[1], 0] * W + gx[m[0], 0, m[2]]).astype(np.int64)
                zz = z[m]
                ff = idx[m[0]]
                order = np.lexsort((zz, pix))
                pix, zz, ff = pix[order], zz[order], ff[order]
                first = np.ones(len(pix), dtype=bool)
                first[1:] = pix[1:] != pix[:-1]
                pix, zz, ff = pix[first], zz[first], ff[first]
                win = zz < zbuf[pix]
                zbuf[pix[win]] = zz[win]
                fid[pix[win]] = ff[win]
        lo = s
        if lo >= size[ok].max(initial=0):
            break
        s *= 2
    return fid


def render_views(
    V: np.ndarray,
    F: np.ndarray,
    face_rgb: np.ndarray,
    angles=(0, 45, 135, 180, 270),
    width: int = 460,
    height: int = 600,
    ssaa: int = 2,
    title: str | None = None,
    legend: list[tuple[str, str]] | None = None,
) -> Image.Image:
    """Orthographic views around Z.  Angle 0 looks at the front (from -Y).
    face_rgb: (m,3) uint8.  legend: [(hex, label), ...]."""
    V = np.asarray(V, dtype=np.float64)
    F = np.asarray(F, dtype=np.int64)
    face_rgb = np.asarray(face_rgb, dtype=np.float64)[:, :3]
    pad = 0.06
    # common scale for all angles so views are comparable
    c = (V.min(0) + V.max(0)) / 2 if len(V) else np.zeros(3)
    P = V - c
    r_xy = np.sqrt((P[:, 0] ** 2 + P[:, 1] ** 2).max()) if len(V) else 1.0
    half_h = np.abs(P[:, 2]).max() if len(V) else 1.0
    W, H = width * ssaa, height * ssaa
    scale = min((W * (1 - 2 * pad)) / (2 * max(r_xy, 1e-9)), (H * (1 - 2 * pad)) / (2 * max(half_h, 1e-9)))
    views = []
    for ang in angles:
        R = _rot_z(-ang)
        Q = P @ R.T
        tri = Q[F]  # (m,3,3)
        xy = np.empty((len(F), 3, 2))
        xy[..., 0] = W / 2 + tri[..., 0] * scale
        xy[..., 1] = H / 2 - tri[..., 2] * scale
        fid = rasterize(xy, tri[..., 1], W, H)
        # shading: headlight + key light from upper-left-front
        n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-20
        view = np.array([0.0, -1.0, 0.0])
        key = np.array([-0.45, -0.75, 0.5])
        key /= np.linalg.norm(key)
        nd = n * np.sign(n @ view)[:, None]  # winding-agnostic: face the viewer
        shade = 0.42 + 0.38 * np.clip(nd @ view, 0, 1) + 0.28 * np.clip(nd @ key, 0, 1)
        img = np.empty((H * W, 3))
        img[:] = BG
        hit = fid >= 0
        img[hit] = np.clip(face_rgb[fid[hit]] * shade[fid[hit], None], 0, 255)
        im = Image.fromarray(img.reshape(H, W, 3).astype(np.uint8))
        if ssaa > 1:
            im = im.resize((width, height), Image.LANCZOS)
        d = ImageDraw.Draw(im)
        d.text((8, 6), f"{ang:g}°", fill=(60, 60, 60), font=_font(16))
        views.append(im)
    header = 34 if title else 0
    footer = 0
    if legend:
        footer = 30 + 26 * ((len(legend) + 3) // 4)
    sheet = Image.new("RGB", (width * len(views), height + header + footer), (255, 255, 255))
    for i, v in enumerate(views):
        sheet.paste(v, (i * width, header))
    d = ImageDraw.Draw(sheet)
    if title:
        d.text((10, 8), title, fill=(20, 20, 20), font=_font(18))
    if legend:
        col_w = sheet.width // 4
        y0 = height + header + 12
        for i, (hx, label) in enumerate(legend):
            x = 12 + (i % 4) * col_w
            y = y0 + (i // 4) * 26
            d.rectangle([x, y, x + 20, y + 20], fill=hx, outline=(0, 0, 0))
            d.text((x + 28, y + 2), label, fill=(20, 20, 20), font=_font(15))
    return sheet


_FONTS: dict = {}


def _font(size: int):
    if size not in _FONTS:
        f = None
        for name in ("DejaVuSans.ttf", "Arial.ttf", "Helvetica.ttc"):
            try:
                f = ImageFont.truetype(name, size)
                break
            except OSError:
                continue
        _FONTS[size] = f or ImageFont.load_default()
    return _FONTS[size]


def distinct_colors(n: int) -> np.ndarray:
    """n visually distinct colours (golden-angle hues)."""
    out = []
    for i in range(n):
        h = (i * 0.618033988749895) % 1.0
        s, v = 0.65 + 0.25 * ((i // 7) % 2), 0.95 - 0.25 * ((i // 3) % 2)
        k = np.array([5, 3, 1]) + h * 6
        k = k % 6
        rgb = v - v * s * np.clip(np.minimum(np.minimum(k, 4 - k), 1), 0, 1)
        out.append(rgb * 255)
    return np.round(np.array(out)).astype(np.uint8)
