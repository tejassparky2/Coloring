#!/usr/bin/env python3
"""Stage 2 - styled figurine renders with GPT-image-2 (fal.ai) (WORKFLOW.md 3).

Pixar work is TWO passes, both required:
  python3 scripts/generate_render.py projects/$NAME/nobg -o projects/$NAME/renders -s pixar -q medium -v 2
  python3 scripts/generate_render.py projects/$NAME/renders -o projects/$NAME/renders_fixed -s proportion_fix -q medium

The default style is `funko` - pass -s pixar explicitly for pixar work.
Quality: `medium` is the default and the right choice; `high` costs ~3-4x and
every pixar job is two passes.  Reserve `high` for the single approved pose.

Idempotent: an existing output PNG is skipped - delete it to regenerate.
Variants: -v 2 writes <name>_v1.png, <name>_v2.png; -v 1 keeps <name>.png
(so the proportion-fix pass preserves the _vN names the review PDF groups by).

For a small LOCAL edit of an approved render (remove a tikka, blacken
glasses) use --edit "instruction": a narrow, low-quality edit that forbids
collateral change.  ALWAYS branch edits off the pristine approved image,
never off a previous edit - chained edits go "deep fried" in 2-3 passes.
"""

from __future__ import annotations

import argparse
import sys
import threading
from pathlib import Path

from _util import add_batch_args, list_images, run_batch

NO_JUNK = ("No text, no letters, no logos, no watermark, no signature, no frame, no base, "
           "no plinth, no stand, no pedestal, no ground shadow.")

STYLES = {
    "pixar": (
        "Turn this photo of a person into a stylised 3D animated-feature character figurine "
        "(DreamWorks / Pixar style CG): smooth sculpted forms, slightly enlarged expressive eyes, "
        "soft skin, clean stylised hair shapes. TOP PRIORITY: the figurine must be immediately "
        "recognisable as THIS specific person - keep their face shape, skin tone, hairstyle, hair "
        "colour, facial hair, glasses and any distinguishing features. Full body, standing, facing the "
        "camera, natural relaxed pose, feet flat on the ground. Keep the outfit from the photo but make "
        "each garment a single solid colour, with golden or silver borders and trim where the original "
        "is decorated; no busy patterns or prints. Matte painted finish, even soft studio lighting, "
        "plain pure white background, whole figure in frame and centred. " + NO_JUNK
    ),
    "funko": (
        "Turn this photo of a person into a collectible vinyl pop-figure (Funko Pop style): large "
        "rounded-square head, small body, simple black dot eyes, small simple smile, arms folded across "
        "the chest, standing. Keep the person's hairstyle, hair colour, skin tone, glasses, facial hair "
        "and clothing colours so they are recognisable. Matte finish, even lighting, plain pure white "
        "background, whole figure centred. No box or packaging. " + NO_JUNK
    ),
    "proportion_fix": (
        "This is a render of a stylised 3D figurine. Re-proportion it into a collectible figurine with "
        "an oversized head: enlarge the head so it fills about 40% of the image height and shrink the "
        "body to match, keeping the whole figure in frame. Keep EVERYTHING else the same: likeness, "
        "facial features, expression, hairstyle, colours, clothing, accessories, pose, art style, "
        "lighting and the plain white background. " + NO_JUNK
    ),
    "proportion_fix_pet": (
        "This is a render of a stylised 3D pet figurine. KEEP the animal's natural head size and body "
        "proportions. Put it in a sturdy, stable standing pose suitable for a 3D-printed figurine: all "
        "legs on the ground, slightly apart, paws flat. Keep the same breed look, markings, colours, "
        "art style and plain white background. " + NO_JUNK
    ),
    "fix_spectacles": (
        "Make the eyeglass frames solid black and slightly thicker so they are clearly visible. "
        "DO NOT CHANGE ANYTHING ELSE: same face, expression, hair, clothing, colours, pose, style, "
        "lighting and white background."
    ),
}


def out_names(stem: str, variants: int) -> list[str]:
    return [f"{stem}.png"] if variants == 1 else [f"{stem}_v{i}.png" for i in range(1, variants + 1)]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="image or directory (nobg/ for pass 1, renders/ for pass 2)")
    ap.add_argument("-o", "--output-dir", required=True)
    ap.add_argument("-s", "--style", choices=sorted(STYLES), default="funko",
                    help="prompt key (default funko - pass -s pixar for pixar work)")
    ap.add_argument("-q", "--quality", choices=["low", "medium", "high"], default=None,
                    help="default medium (low for --edit)")
    ap.add_argument("-v", "--variants", type=int, default=1, help="options per image")
    ap.add_argument("-e", "--extra", help="text appended to the prompt, e.g. 'red saree with gold border'")
    ap.add_argument("--edit", metavar="INSTRUCTION",
                    help="targeted local edit instead of a style (quality low unless -q given explicitly)")
    add_batch_args(ap)
    a = ap.parse_args(argv)

    import _fal

    out = Path(a.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    if a.edit:
        prompt = f"{a.edit.rstrip('.')}. DO NOT CHANGE ANYTHING ELSE."
        quality = a.quality or "low"
    else:
        prompt = STYLES[a.style]
        quality = a.quality or "medium"
    if a.extra:
        prompt += " " + a.extra
    if quality == "high":
        print("NOTE: -q high costs ~3-4x medium; reserve it for the single approved pose")

    jobs = []
    for img in list_images(a.input, a.limit):
        for name in out_names(img.stem, a.variants):
            dest = out / name
            if dest.exists():
                print(f"skip {dest.name} (exists)")
                continue
            jobs.append((img, dest))
    if not jobs:
        print("nothing to do")
        return 0
    urls: dict[Path, str] = {}
    lock = threading.Lock()

    def one(job):
        img, dest = job
        with lock:  # one upload per source image, even with -v 2 in parallel
            if img not in urls:
                urls[img] = _fal.upload(img)
        res = _fal.run(_fal.GPT_IMAGE_EDIT, {"prompt": prompt, "image_urls": [urls[img]],
                                             "quality": quality, "output_format": "png"})
        _fal.download(res["images"][0]["url"], dest)
        print(f"wrote {dest}", flush=True)

    fails = run_batch(one, jobs, a.workers, lambda j: j[1].name)
    print(f"{len(jobs) - fails}/{len(jobs)} render(s); style={'edit' if a.edit else a.style} quality={quality}")
    if a.style == "pixar" and not a.edit:
        print(f"next (required): python3 scripts/generate_render.py {out} -o {out.parent / 'renders_fixed'} "
              "-s proportion_fix -q medium")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
