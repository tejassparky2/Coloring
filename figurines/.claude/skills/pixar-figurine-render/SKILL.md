---
name: pixar-figurine-render
description: Stages 1-2 of the figurine pipeline - turn a client photo into stylised (pixar/funko) figurine renders and a review PDF for the client. The images are made by the user in ChatGPT from prompts this skill writes; nothing calls an image API. Use when a new figurine job arrives with photos, when asked for renders, variants, a proportion fix, a glasses/tikka touch-up, prompts for ChatGPT, importing ChatGPT images, or a review PDF. Stops at the human approval gate; never calls Tripo.
---

# Photo → ChatGPT prompts → figurine renders → review PDF

The renders are made by the **user in ChatGPT**. Your job:

- prepare the photos;
- write the prompt sheet and show the user the prompts;
- file the images they bring back;
- check them;
- build the PDF.

No API keys are involved. Run everything from `figurines/`:

```bash
cd figurines
NAME=<short-slug>                      # client-jun17, devanshi, couple-realistic
mkdir -p projects/$NAME/input && cp <photo(s)> projects/$NAME/input/
```

## 1. Prepare the photo(s) (local)

**Look at every photo first** (open it with Read). Decide:

- who is to be rendered;
- whether they wear glasses;
- whether it is a pet.

```bash
python3 scripts/prep_photos.py projects/$NAME/input -o projects/$NAME/photos_prepped
# group photo: crop each person out (fractions of width,height; keep the whole person + margin)
python3 scripts/prep_photos.py projects/$NAME/input -o projects/$NAME/photos_prepped \
  --crop mum=family.jpg:0.02,0.10,0.40,1.0 --crop dad=family.jpg:0.38,0.05,0.75,1.0
```

Look at the crops. Then write `projects/$NAME/photos_prepped/subjects.json` for anything the prompts
should know:

```json
{"dad": {"glasses": true}, "bruno": {"pet": true},
 "family": {"subject": "the woman on the left in the red saree"}}
```

- `glasses`: the prompt asks for solid black, clearly visible frames. This replaces fal/Moondream
  spectacle detection.
- `pet`: pass 2 uses the pet proportions.
- `subject`: for an uncropped group photo, says who to render.

There is no background removal. The prompts ask ChatGPT for a plain white background.

## 2. Two ChatGPT passes, both required for pixar

```bash
python3 scripts/chatgpt_prompts.py projects/$NAME/photos_prepped -o projects/$NAME/renders -s pixar -v 2
```

This prints, and writes to `renders/CHATGPT_pixar.md`, one block per photo:

- the file to attach;
- the exact prompt;
- the names to save the results as (`me_v1.png`, `me_v2.png`).

**Give the user that sheet** in your reply, with each prompt in a copyable code block. Tell them:

- make one image per request;
- start a new chat for each variant;
- paste the prompt unchanged;
- download each result at full size.

They bring the images back as files (uploaded, or in a folder). File them:

```bash
python3 scripts/import_images.py projects/$NAME/renders --from <folder with the downloads>
python3 scripts/import_images.py projects/$NAME/renders a.png b.png       # or explicit files, in sheet order
python3 scripts/import_images.py projects/$NAME/renders --as me_v2.png x.png --force   # fix one slot
python3 scripts/import_images.py projects/$NAME/renders --status
```

How files are matched to slots:

- A file already named like a slot goes to that slot.
- Every other file fills the empty slots in sheet order: command-line order, or oldest first for
  `--from`.
- **Open the imported images and check that each landed on the right person.** Fix any slip with
  `--as`.
- A "small: a preview?" warning means they saved a thumbnail. Ask for the full-size download.

Then pass 2, on the pass-1 renders:

```bash
python3 scripts/chatgpt_prompts.py projects/$NAME/renders -o projects/$NAME/renders_fixed -s proportion_fix
# ... user makes them ...
python3 scripts/import_images.py projects/$NAME/renders_fixed --from <folder>
```

- **`-s pixar` must be passed explicitly.** The script default is `funko`.
- Pets get the pet variant automatically from `subjects.json` (`proportion_fix_pet`, which keeps
  the natural head size).
- `-e "red saree with gold border"` appends to every prompt.
- Sources whose outputs already exist are left off the sheet. Delete a PNG to ask for it again.
- **No ChatGPT MCP or CLI is used.** If an image-generation tool is connected in a later session,
  feed it the prompts from the sheet and still file the results with `import_images.py`.

## 3. Open every PNG in `renders_fixed/` before building the PDF

Check each one for:

- an oversized head (about 40% of the frame)
- likeness to the source photo
- correct clothing colours
- glasses present where `subjects.json` says so
- no stray text, logos, watermark or invented base/plinth
- a plain white background

Write a fresh sheet for any that fail, after deleting them.

## 4. Review PDF, built from renders_fixed (not renders)

```bash
python3 scripts/make_review_pdf.py projects/$NAME/photos_prepped projects/$NAME/renders_fixed \
  -o projects/$NAME/review.pdf --source-dir projects/$NAME/input \
  --title "Pixar-Style Figurine Render - Review"
```

Send it and ask which option to take forward.

## Editing an approved render

- **Small local change** (remove a tikka, blacken glasses): use a narrow edit prompt that forbids
  collateral change:
  `python3 scripts/chatgpt_prompts.py approved/me.png -o edits --edit "Remove the tikka from the forehead"`
  Glasses also have a preset: `-s fix_spectacles`. Import the result the same way.
- **Whole-image restyle:** use a full style pass (`-s <style>`).
- **Always branch from the pristine approved image, never from a previous edit.** Chained edits go
  visibly "deep fried" after 2–3 passes. In ChatGPT, that means a new chat with the original
  attached, not "edit it again".

## ⛔ The approval gate

Do **not** run any Tripo step until a human has approved a **specific** render. That covers
`image_to_3d.py`, `gen_textured_for_color.py`, `segment_paint_3mf.py`, `split_painted_3mf.py` and
any `tripo_*` MCP tool. Tripo spends credits; renders are cheap. If you are unsure which render is
approved, stop and ask. Copy the chosen file(s) into `projects/$NAME/approved/`. That folder is the
only input to Stage 3. Then continue with the `figurine-colorize` skill.

Before building any new tool, look at the other skills, `git status` and `git worktree list`.
Tools have been reinvented badly while working versions sat uncommitted.
