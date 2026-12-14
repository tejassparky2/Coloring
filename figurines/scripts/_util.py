"""Batch helpers shared by the image and Tripo scripts."""

from __future__ import annotations

import concurrent.futures as cf
import traceback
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


def run_batch(fn, items, workers: int = 5, label=lambda x: str(x)) -> int:
    """Run fn(item) in a thread pool; print failures; return the failure count."""
    failures = 0
    if workers <= 1 or len(items) <= 1:
        for it in items:
            try:
                fn(it)
            except Exception as e:  # noqa: BLE001
                failures += 1
                print(f"FAILED {label(it)}: {type(e).__name__}: {e}", flush=True)
        return failures
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fn, it): it for it in items}
        for f in cf.as_completed(futs):
            try:
                f.result()
            except Exception as e:  # noqa: BLE001
                failures += 1
                print(f"FAILED {label(futs[f])}: {type(e).__name__}: {e}", flush=True)
                traceback.print_exc()
    return failures


def add_batch_args(ap, workers_default: int = 5):
    ap.add_argument("-n", "--limit", type=int, help="only the first N images")
    ap.add_argument("-w", "--workers", type=int, default=workers_default, help="parallel workers")
