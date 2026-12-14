#!/usr/bin/env python3
"""Stage 2 - styled figurine renders, made by YOU in ChatGPT (WORKFLOW.md 3).

Nothing here calls an image API.  This writes a hand-off sheet: for every
source image, which file to attach in ChatGPT, the exact prompt to paste, and
the file name to save each result as.  Bring the images back with
import_images.py, which files them under those names.

Pixar work is TWO passes, both required:
  python3 scripts/chatgpt_prompts.py projects/$NAME/photos_prepped -o projects/$NAME/renders -s pixar -v 2
    ... make them in ChatGPT, then:  python3 scripts/import_images.py projects/$NAME/renders --from ~/Downloads
  python3 scripts/chatgpt_prompts.py projects/$NAME/renders -o projects/$NAME/renders_fixed -s proportion_fix
    ... make them, then:             python3 scripts/import_images.py projects/$NAME/renders_fixed --from ~/Downloads

The default style is `funko` - pass -s pixar explicitly for pixar work.
Variants: -v 2 expects <name>_v1.png, <name>_v2.png; -v 1 keeps <name>.png
(so the proportion-fix pass preserves the _vN names the review PDF groups by).
Sources whose outputs already exist are left off the sheet.

Per-subject notes go in photos_prepped/subjects.json (found from either pass;
or --subjects FILE):
  {"family": {"subject": "the woman on the left in the red saree"},
   "dad":    {"glasses": true},
   "bruno":  {"pet": true}}
  subject  -> for group photos: who to render (everyone else is ignored)
  glasses  -> the prompt asks for solid black, clearly visible frames
  pet      -> proportion_fix uses the pet variant (natural proportions)
Look at the photos and write this file before making the sheet.

For a small LOCAL edit of an approved render (remove a tikka, blacken
glasses) use --edit "instruction" (or -s fix_spectacles): a narrow edit that
forbids collateral change.  ALWAYS edit the pristine approved image, never a
previous edit - chained edits go "deep fried" in 2-3 passes.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from _util import list_images

NO_JUNK = ("No text, no letters, no logos, no watermark, no signature, no frame, no base, "
           "no plinth, no stand, no pedestal, no ground shadow.")
PORTRAIT = "Make it a single tall portrait image (2:3)."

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
        "Edit this image: make the eyeglass frames solid black and slightly thicker so they are clearly "
        "visible. DO NOT CHANGE ANYTHING ELSE: same face, expression, hair, clothing, colours, pose, "
        "style, lighting and white background."
    ),
}
GENERATIVE = {"pixar", "funko", "proportion_fix", "proportion_fix_pet"}

HOWTO = """\
How to make these in ChatGPT:
  * One image per request.  For each further variant start a NEW chat, attach
    the same file again and paste the same prompt (a fresh chat avoids drift).
  * Paste the prompt exactly; do not let ChatGPT rewrite it.
  * Download each result at full size (not a screenshot or preview).
  * Save it under the name given, or just download them in order and run
    import_images.py --from <downloads dir>; it files them in sheet order.
"""


def out_names(stem: str, variants: int) -> list[str]:
    return [f"{stem}.png"] if variants == 1 else [f"{stem}_v{i}.png" for i in range(1, variants + 1)]


def subject_key(stem: str, notes: dict) -> dict:
    """Notes for a source; renders named <stem>_vN fall back to <stem>."""
    if stem in notes:
        return notes[stem]
    return notes.get(re.sub(r"_v\d+$", "", stem), {})


def build_prompt(style: str, edit: str | None, extra: str | None, note: dict) -> tuple[str, str]:
    """(effective style, prompt) for one source."""
    if edit:
        style = "edit"
        prompt = f"Edit this image: {edit.rstrip('.')}. DO NOT CHANGE ANYTHING ELSE."
    else:
        if style == "proportion_fix" and note.get("pet"):
            style = "proportion_fix_pet"
        prompt = STYLES[style]
        if note.get("subject") and style in ("pixar", "funko"):
            prompt = (f"The subject is {note['subject'].rstrip('.')}; ignore everyone else in the photo. "
                      + prompt)
        if note.get("glasses") and style in GENERATIVE:
            prompt += " They wear glasses: keep the frames, drawn solid black and clearly visible."
        if style in GENERATIVE:
            prompt += " " + PORTRAIT
    if extra:
        prompt += " " + extra.strip()
    return style, prompt


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="image or directory (photos_prepped/ for pass 1, renders/ for pass 2)")
    ap.add_argument("-o", "--output-dir", required=True, help="where the finished images will live")
    ap.add_argument("-s", "--style", choices=sorted(STYLES), default="funko",
                    help="prompt key (default funko - pass -s pixar for pixar work)")
    ap.add_argument("-v", "--variants", type=int, default=1, help="options per image")
    ap.add_argument("-e", "--extra", help="text appended to every prompt, e.g. 'red saree with gold border'")
    ap.add_argument("--edit", metavar="INSTRUCTION", help="targeted local edit instead of a style")
    ap.add_argument("--subjects", help="per-subject notes JSON (default <input dir>/subjects.json)")
    ap.add_argument("-n", "--limit", type=int, default=None, help="only the first N images")
    a = ap.parse_args(argv)

    src = Path(a.input)
    base = src if src.is_dir() else src.parent
    cands = [Path(a.subjects)] if a.subjects else [
        base / "subjects.json", base.parent / "photos_prepped" / "subjects.json", base.parent / "subjects.json"]
    notes_path = next((c for c in cands if c.exists()), None)
    notes = json.loads(notes_path.read_text()) if notes_path else {}
    if notes_path:
        print(f"subject notes: {notes_path}")
    out = Path(a.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    label = "edit" if a.edit else a.style

    jobs = []
    for img in list_images(src, a.limit):
        targets = [out / n for n in out_names(img.stem, a.variants)]
        todo = [t for t in targets if not t.exists()]
        if not todo:
            print(f"skip {img.name}: {', '.join(t.name for t in targets)} exist")
            continue
        style, prompt = build_prompt(a.style, a.edit, a.extra, subject_key(img.stem, notes))
        jobs.append({"source": str(img.resolve()), "style": style, "prompt": prompt,
                     "save_as": [str(t.resolve()) for t in todo]})
    if not jobs:
        print("nothing to do - every output exists")
        return 0

    manifest = out / f"chatgpt_{label}.json"
    manifest.write_text(json.dumps({"created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                    "style": label, "jobs": jobs}, indent=2) + "\n")
    total = sum(len(j["save_as"]) for j in jobs)
    lines = [f"# ChatGPT sheet - {label} ({total} image{'s' * (total != 1)})", "", HOWTO]
    for i, j in enumerate(jobs, 1):
        n = len(j["save_as"])
        lines += [f"## {i}. {Path(j['source']).stem}  -  make {n} image{'s' * (n != 1)}", "",
                  f"Attach: `{j['source']}`", "", "Prompt:", "", "```text", j["prompt"], "```", "",
                  "Save as: " + ", ".join(f"`{Path(p).name}`" for p in j["save_as"]) + f"  (in `{out}`)", ""]
    lines += ["Then:", "", "```", f"python3 scripts/import_images.py {out} --from <folder with the downloads>",
              "```", ""]
    sheet = out / f"CHATGPT_{label}.md"
    sheet.write_text("\n".join(lines))
    print("\n".join(lines))
    print(f"(sheet: {sheet}   manifest: {manifest})")
    if a.style == "pixar" and not a.edit:
        print(f"after importing, pass 2 is required: python3 scripts/chatgpt_prompts.py {out} "
              f"-o {out.parent / 'renders_fixed'} -s proportion_fix")
    return 0


if __name__ == "__main__":
    sys.exit(main())
