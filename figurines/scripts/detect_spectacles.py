#!/usr/bin/env python3
"""Detect glasses in photos/renders (Moondream2 visual query on fal.ai), to
decide which renders need the `fix_spectacles` touch-up.

  python3 scripts/detect_spectacles.py projects/$NAME/nobg [-o projects/$NAME/spectacles.json]

Then, for each "yes":
  python3 scripts/generate_render.py <render.png> -o <dir> -s fix_spectacles -q low
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from _util import add_batch_args, list_images, run_batch

PROMPT = "Is the person in this image wearing glasses or spectacles? Answer with only yes or no."


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="image or directory")
    ap.add_argument("-o", "--output", help="JSON report (default <input dir>/spectacles.json)")
    add_batch_args(ap)
    a = ap.parse_args(argv)

    import _fal

    imgs = list_images(a.input, a.limit)
    found: dict[str, str] = {}

    def one(img: Path):
        res = _fal.run(_fal.MOONDREAM_QUERY, {"image_url": _fal.upload(img), "prompt": PROMPT})
        ans = str(res.get("output", "")).strip().lower()
        found[img.name] = "yes" if ans.startswith("yes") else "no" if ans.startswith("no") else f"unclear: {ans}"
        print(f"{img.name}: {found[img.name]}", flush=True)

    fails = run_batch(one, imgs, a.workers, lambda p: p.name)
    src = Path(a.input)
    dest = Path(a.output) if a.output else (src if src.is_dir() else src.parent) / "spectacles.json"
    dest.write_text(json.dumps(dict(sorted(found.items())), indent=2))
    print(f"wrote {dest}")
    yes = [k for k, v in found.items() if v == "yes"]
    if yes:
        print("glasses on: " + ", ".join(yes) + "  -> consider -s fix_spectacles on their renders")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
