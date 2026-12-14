---
name: pixar-figurine-render
description: Stages 1-2 of the figurine pipeline - turn a client photo into stylised (pixar/funko) figurine renders and a review PDF for the client. Use when a new figurine job arrives with photos, when asked for renders, variants, a proportion fix, a glasses/tikka touch-up, or a review PDF. Stops at the human approval gate; never calls Tripo.
---

# Photo → figurine renders → review PDF

Run everything from `figurines/` with the keys loaded:

```bash
cd figurines && set -a; source .env; set +a
NAME=<short-slug>                      # client-jun17, devanshi, couple-realistic
mkdir -p projects/$NAME/input && cp <photo(s)> projects/$NAME/input/
```

## 1. Prepare the photo(s)

```bash
# group photo only: crop each person (Moondream2)
python3 scripts/extract_people.py projects/$NAME/input -o projects/$NAME/extracted
# background -> white, cropped, SQUARE (BiRefNet v2)
python3 scripts/remove_bg.py projects/$NAME/input -o projects/$NAME/nobg   # or .../extracted
```

## 2. Two render passes, both required for pixar

```bash
python3 scripts/generate_render.py projects/$NAME/nobg -o projects/$NAME/renders -s pixar -q medium -v 2
python3 scripts/generate_render.py projects/$NAME/renders -o projects/$NAME/renders_fixed -s proportion_fix -q medium
```

- **`-s pixar` must be passed explicitly.** The script default is `funko`.
- **`-q medium`.** `high` costs about 3–4× as much, and every pixar job is two passes. Keep `high`
  for the single final approved pose.
- Pets use `-s proportion_fix_pet` instead of `proportion_fix`, which keeps the natural head size.
- `-e "red saree with gold border"` appends to the prompt.
- Outputs are idempotent. Delete a PNG to regenerate it.

## 3. Open every PNG in `renders_fixed/` before building the PDF

Check each one for:

- an oversized head (about 40% of the frame)
- likeness to the source photo
- correct clothing colours
- no stray text, logos, watermark or invented base/plinth

## 4. Review PDF, built from renders_fixed (not renders)

```bash
python3 scripts/make_review_pdf.py projects/$NAME/nobg projects/$NAME/renders_fixed \
  -o projects/$NAME/review.pdf --source-dir projects/$NAME/input \
  --title "Pixar-Style Figurine Render - Review"
```

Send it and ask which option to take forward.

## Editing an approved render

- **Small local change** (remove a tikka, blacken glasses): use a narrow, low-quality edit that
  forbids collateral change.
  `python3 scripts/generate_render.py approved/me.png -o edits --edit "Remove the tikka from the forehead"`
  Glasses also have a preset: `-s fix_spectacles`. `scripts/detect_spectacles.py` finds who wears
  glasses.
- **Whole-image restyle:** use a full style pass (`-s <style>`).
- **Always branch from the pristine approved image, never from a previous edit.** Chained edits go
  visibly "deep fried" after 2–3 passes.

## ⛔ The approval gate

Do **not** run any Tripo script (`image_to_3d.py`, `gen_textured_for_color.py`,
`segment_paint_3mf.py`, `split_painted_3mf.py`) until a human has approved a **specific** render.
Tripo spends credits; renders are cheap. If you are unsure which render is approved, stop and ask.
Copy the chosen file(s) into `projects/$NAME/approved/`. That folder is the only input to Stage 3.
Then continue with the `figurine-colorize` skill.

Before building any new tool, look at the other skills, `git status` and `git worktree list`.
Tools have been reinvented badly while working versions sat uncommitted.
