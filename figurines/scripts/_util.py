"""Small helpers shared by the scripts."""

from __future__ import annotations

from pathlib import Path

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".bmp", ".tif", ".tiff"}


def list_images(src, limit: int | None = None) -> list[Path]:
    """A file, or the images directly inside a directory (sorted)."""
    src = Path(src)
    if src.is_file():
        files = [src]
    elif src.is_dir():
        files = sorted(p for p in src.iterdir() if p.suffix.lower() in IMAGE_EXTS and not p.name.startswith("."))
    else:
        raise SystemExit(f"{src}: no such file or directory")
    if limit:
        files = files[:limit]
    if not files:
        raise SystemExit(f"{src}: no images found ({', '.join(sorted(IMAGE_EXTS))})")
    return files
