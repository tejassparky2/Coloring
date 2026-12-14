#!/usr/bin/env python3
"""Bring ChatGPT images back into the project, under the names the sheet
from chatgpt_prompts.py asked for.

  python3 scripts/import_images.py projects/$NAME/renders --from ~/Downloads/chatgpt
  python3 scripts/import_images.py projects/$NAME/renders a.png b.png c.png
  python3 scripts/import_images.py projects/$NAME/renders --as alice_v2.png new.png   # one specific slot
  python3 scripts/import_images.py projects/$NAME/renders --status

Matching: a file whose name already equals a wanted name (alice_v1.png, or
alice_v1.webp) goes to that slot; every other file fills the still-empty slots
in sheet order - files given on the command line in the order given, files
from --from oldest first (download order).  So downloading in sheet order and
pointing --from at the folder is enough.  Check the printed mapping (or look
at the images); fix a slip with --as ... --force.

Every image is saved as PNG, EXIF-rotated, transparency flattened onto white.
Existing slots are never overwritten without --force.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image, ImageOps

from _util import IMAGE_EXTS


def load_manifest(out: Path, name: str | None) -> tuple[Path, dict]:
    if name:
        p = Path(name) if Path(name).exists() else out / name
    else:
        cands = sorted(out.glob("chatgpt_*.json"), key=lambda p: p.stat().st_mtime)
        if not cands:
            raise SystemExit(f"{out}: no chatgpt_*.json - run chatgpt_prompts.py first")
        p = cands[-1]
    return p, json.loads(p.read_text())


def save_png(src: Path, dst: Path) -> tuple[int, int]:
    im = ImageOps.exif_transpose(Image.open(src))
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
        im = Image.alpha_composite(bg, im)
    im = im.convert("RGB")
    dst.parent.mkdir(parents=True, exist_ok=True)
    im.save(dst, "PNG")
    return im.size


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out_dir", help="the -o folder given to chatgpt_prompts.py")
    ap.add_argument("files", nargs="*", help="downloaded images, in sheet order")
    ap.add_argument("--from", dest="from_dir", help="folder of downloaded images (taken oldest first)")
    ap.add_argument("--as", dest="as_name", help="put the single given file in this slot (e.g. alice_v2.png)")
    ap.add_argument("--manifest", help="which chatgpt_*.json (default: the newest in out_dir)")
    ap.add_argument("--status", action="store_true", help="only list filled and missing slots")
    ap.add_argument("--force", action="store_true", help="overwrite a filled slot")
    a = ap.parse_args(argv)

    out = Path(a.out_dir)
    mpath, man = load_manifest(out, a.manifest)
    slots = [Path(p) for j in man["jobs"] for p in j["save_as"]]
    print(f"manifest {mpath.name}: {len(slots)} slot(s), style {man.get('style')}")

    inputs = [Path(f) for f in a.files]
    if a.from_dir:
        d = Path(a.from_dir)
        inputs += sorted((p for p in d.iterdir() if p.suffix.lower() in IMAGE_EXTS and not p.name.startswith(".")),
                         key=lambda p: (p.stat().st_mtime, p.name))
    inputs = [p for p in inputs if p.resolve() not in {s.resolve() for s in slots}]
    for p in inputs:
        if not p.is_file():
            raise SystemExit(f"{p}: not found")

    plan: list[tuple[Path, Path]] = []
    if not a.status:
        if a.as_name:
            if len(inputs) != 1:
                raise SystemExit("--as takes exactly one file")
            hit = [s for s in slots if s.name == a.as_name or s.stem == Path(a.as_name).stem]
            if not hit:
                raise SystemExit(f"{a.as_name} is not a slot in {mpath.name}: {', '.join(s.name for s in slots)}")
            plan.append((inputs[0], hit[0]))
        else:
            free = [s for s in slots if a.force or not s.exists()]
            rest = []
            for p in inputs:
                hit = [s for s in free if s.stem == p.stem]
                if hit:
                    plan.append((p, hit[0]))
                    free.remove(hit[0])
                else:
                    rest.append(p)
            for p in rest:
                if not free:
                    print(f"  no empty slot left for {p.name} - ignored")
                    continue
                plan.append((p, free.pop(0)))

    for src, dst in plan:
        if dst.exists() and not a.force:
            print(f"  {dst.name}: already filled - use --force to replace")
            continue
        w, h = save_png(src, dst)
        warn = "   <- small: a preview, not the full-size download?" if max(w, h) < 768 else ""
        print(f"  {src.name}  ->  {dst}  ({w}x{h}){warn}")

    missing = [s for s in slots if not s.exists()]
    print(f"{len(slots) - len(missing)}/{len(slots)} filled")
    for s in missing:
        print(f"  missing: {s.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
