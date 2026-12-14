> **Source:** this is the pipeline specification this repository implements, copied from
> <https://gist.github.com/apoorvumang/05336c91ab6d6e3922c07adc10125fdd> (fetched 2026-12-14).
> Section numbers here are the ones the scripts' docstrings cite ("WORKFLOW.md 5.2").
>
> **Where this implementation differs from the text below** (details in `../README.md`, "Deviations"):
> - **Images: ChatGPT, not fal.ai.** Wherever the text calls fal.ai (BiRefNet, Moondream,
>   GPT-image-2), this repo writes the prompts instead (`chatgpt_prompts.py`). You make the images
>   in ChatGPT and `import_images.py` files them. Stage 1 is local (`prep_photos.py`: crop and
>   resize; no background removal, because the prompts ask for a white background). The prompts in
>   section 3 are used verbatim.
> - **Stage 3 by hand on tripo3d.ai.** The user generates the model on the Tripo website (their
>   subscription credits) and exports a textured GLB plus a 3MF/STL of the same model.
>   `import_tripo_web.py` checks and files them: colour present, watertight, same model. The
>   MCP-driven `gen_textured_for_color.py` / `image_to_3d.py` remain as the API-credit alternative.
> - **Tripo: through the Tripo MCP, not the HTTP API.** Wherever the text has a script call Tripo,
>   the script instead prints the Tripo MCP tool calls and exits 3. Claude runs them after the user
>   confirms the cost (`tripo_image_to_3d`, `tripo_convert`, `tripo_segment`,
>   `tripo_mesh_complete`, then `tripo_download`), and the re-run picks up the downloads. The
>   model is **H3.5 (`v3.5-20261108`)**, not v3.1. The rules are unchanged: `pbr=false`, `3MF` is
>   the convert format, and both halves come from one model task.
> - **Dependencies.** The list in 1.2 is still incomplete: trimesh's 3MF support also needs
>   `networkx` and `lxml`. `scripts/requirements.txt` here is complete and has no API clients.
> - **`colorize_3mf.py --preview`** uses the same exact z-buffer renderer as `render_3mf.py`, so
>   the speckle trap in 6.1 cannot happen. Sign-off is still `render_3mf.py` on the shipped file.
> - **Experiment log.** `docs/auto_coloring.md` holds only summaries of the EXP entries this text
>   cites. The raw measurements were not part of the source, and they were made on Tripo v3.1.

---

# Photo → Pixar Render → 3D Model → Coloured Print: The Full Workflow

A complete, replicable specification of the figurine pipeline: from a client photo, through a
stylised "pixarified" render, to a watertight multi-filament 3MF a slicer can print.

**Audience: an AI coding agent (plus its human) reproducing this pipeline from scratch.** Every
command is literal and runnable. Every non-obvious step carries the reason it exists, because most
of the steps here are scar tissue from a specific failure — the traps are the valuable part, not
the happy path.

---

## 0. The shape of the whole thing

```
  ┌─ STAGE 1 ─────────┐   ┌─ STAGE 2 ──────────────┐   ┌─ STAGE 3 ────────┐   ┌─ STAGE 4 ───────┐
  │ photo             │   │ PIXARIFICATION         │   │ 3D GENERATION    │   │ COLOURING       │
  │  → extract people │ → │  → styled render       │ → │  → textured GLB  │ → │  → N-filament   │
  │  → remove bg      │   │  → proportion fix      │   │  → watertight    │   │    3MF          │
  │                   │   │  → review PDF          │   │    3MF           │   │                 │
  └───────────────────┘   └───────────┬────────────┘   └──────────────────┘   └────────┬────────┘
     local + fal.ai          fal.ai   │  GPT-image-2         Tripo3D (credits)  local   │
                                      ▼                                                ▼
                            ⛔ HUMAN APPROVAL GATE                            ⛔ STAGE 5: VERIFY
                            Nothing below this line runs                      (never skippable)
                            until a human approves a render.                            │
                                                                                        ▼
                                                                          STAGE 6: SPLIT (optional)
                                                                          only if colours > printer slots
```

Two hard gates define the pipeline's economics and its safety:

1. **The approval gate (end of Stage 2).** Stages 1–2 are cheap image generation. Stage 3 spends
   real 3D-generation credits. *Never cross this line without explicit human approval of a specific
   render.*
2. **The verification gate (Stage 5).** A coloured 3MF that looks fine to every programmatic check
   can still open blank or wrongly-coloured in the slicer. Verification is a separate, mandatory
   step with its own tool.

### Cost and iteration model

Understand this table before you start; it tells you where to spend your time.

| Stage | Cost | Time | Iterate freely? |
|---|---|---|---|
| 1. Photo prep | fal.ai, cents | seconds | Yes |
| 2. Pixarification | fal.ai GPT-image-2; `high` ≈ 3–4× `medium` | ~1 min/variant | Yes, at `medium` |
| 3. Tripo generation | **credits** (~35/model; +40 for segmentation) | 2–4 min/model | **No — run once per image** |
| 4. Colouring / quantising | free, local | ~1–2 min/run | **Yes, endlessly** |
| 5. Verification | free, local | seconds | Always run |
| 6. Splitting | 30–40 credits, then cached free | ~2 min | Pass 1 paid, pass 2 free |

The single most important consequence: **get the geometry from Tripo once, then tune colour locally
as many times as you like.** All Tripo artefacts are cached on disk and re-used, so re-running a
colour pass costs nothing.

---

## 1. Prerequisites

### 1.1 Directory layout

Everything runs from a `figurines/` directory:

```
figurines/
├── .env                  # API keys live HERE (not at repo root)
├── scripts/              # the pipeline code
├── docs/
│   └── auto_coloring.md  # experiment log (EXP-001…EXP-023) — the "why" for everything
├── .claude/skills/       # agent-facing procedures (see 1.4)
├── projects/             # one folder per client batch — gitignored
└── archive/
```

Per-job convention, created fresh for every batch:

```
projects/<slug>/
├── input/          # original photo(s), copied in
├── extracted/      # per-person crops (only when the source is a group photo)
├── nobg/           # background removed → white bg, cropped, square
├── renders/        # raw styled variants: <name>_v1.png, <name>_v2.png
├── renders_fixed/  # after proportion fix — THIS is what ships to the client
├── approved/       # the render(s) the client actually chose
├── models/         # all 3D output
│   ├── <n>_tasks.json     # Tripo task ids (resume/caching — do not delete)
│   ├── <n>_textured.glb   # colour source
│   ├── <n>_geometry.3mf   # watertight geometry
│   ├── <n>_colored.3mf    # DELIVERABLE
│   ├── <n>_colored.obj/.mtl
│   └── <n>_views.png      # verification render
├── review.pdf
└── README.md       # palette, exact commands, deviations — write this, it is the only record
```

`projects/` is gitignored, so **anything worth keeping permanently must go into
`docs/auto_coloring.md` or the skill files**, never only into a project folder.

### 1.2 Dependencies

```bash
pip install requests trimesh numpy fal-client Pillow scipy
```

> ⚠️ The checked-in `scripts/requirements.txt` lists only `requests`, `trimesh`, `numpy`. It is
> **incomplete** — `fal-client` (all fal.ai calls), `Pillow` (image ops and PDF writing) and
> `scipy` (KDTree in the segmentation/split tools) are also required. Install the full list above.
> (`pymupdf`, mentioned in some older notes, is *not* used — `make_review_pdf.py` writes its PDF
> through Pillow.)

### 1.3 API keys

Two services. Put both in `figurines/.env`:

```bash
FAL_KEY=...           # fal.ai: person detection, background removal, GPT-image-2 renders
TRIPO_API_KEY=...     # Tripo3D: image→3D, format conversion, segmentation, hole closing
```

Load them into every shell before running anything:

```bash
cd figurines
set -a; source .env; set +a
```

Scripts read `os.environ["FAL_KEY"]` / `os.environ["TRIPO_API_KEY"]` directly and will raise
`KeyError` if unset.

### 1.4 The skills, and why you should read them

The procedures live as four agent skills under `.claude/skills/`:

| Skill | Covers |
|---|---|
| `pixar-figurine-render` | Stages 1–2: photo → renders → review PDF. Stops at the approval gate. |
| `figurine-colorize` | Stages 3–5, per-vertex colouring. The default colour path. |
| `figurine-blockcolor` | Stage 4 alternative: one flat colour per geometric part. |
| `figurine-split` | Stage 6: split a painted model to fit a slot budget. |

This document is the union of all four plus the README. If you are replicating the pipeline, the
skills carry the *negative* results — the clever ideas that were tried, measured and rejected.
`docs/auto_coloring.md` is the underlying experiment log; entries are referenced as `EXP-0NN`
throughout.

---

## 2. Stage 1 — Photo preparation

### 2.1 Scaffold the job

```bash
cd figurines
set -a; source .env; set +a

NAME=client-jun17                       # short slug: client-jun17, devanshi, couple-realistic
mkdir -p projects/$NAME/input
cp ~/Downloads/<photo>.jpeg projects/$NAME/input/
```

One photo per person. Multiple people = multiple files in `input/`, or one group photo plus the
extraction step below.

### 2.2 Extract individuals (group photos only)

Skip this if you already have one photo per person.

```bash
python3 scripts/extract_people.py projects/$NAME/input -o projects/$NAME/extracted
```

Uses Moondream2 (via fal.ai) to detect and crop each person.

| Flag | Meaning |
|---|---|
| `--padding F` | padding fraction around each crop (default `0.05`) |
| `--object NAME` | what to detect — `person` (default), `dog`, … |
| `--name BASE` | base name for crops (default `<stem>_person_<i>`) |
| `-n N` / `-w N` | limit to N images / parallel workers (default 5) |

### 2.3 Remove background

```bash
python3 scripts/remove_bg.py projects/$NAME/input -o projects/$NAME/nobg
#   ...or projects/$NAME/extracted as input, for group jobs
```

BiRefNet v2 via fal.ai. Output: subject composited on **white**, cropped to the subject, padded to
**square**. Square matters — the downstream image model and the review PDF both assume it.

Flags: `-o`, `-n`, `-w`.

---

## 3. Stage 2 — Pixarification

This is the step that turns a real photograph into a stylised, printable-looking figurine. It is
two GPT-image-2 passes, not one, and both are required.

### 3.1 Pass 1 — the style render

```bash
python3 scripts/generate_render.py projects/$NAME/nobg -o projects/$NAME/renders \
  -s pixar -q medium -v 2
```

**Styles** (`-s`), which are literally the prompt keys in `generate_render.py`:

| Style | What it does |
|---|---|
| `pixar` | DreamWorks/Pixar-style 3D figurine. Prompt's stated priority is that the figurine be **immediately recognisable as the person**. Single-colour clothing with golden/silver borders. |
| `funko` | Funko Pop style — arms folded, simple smile. **This is the script default**, so you must pass `-s pixar` explicitly for pixar work. |
| `proportion_fix` | Second-pass fixer: enlarges head to ~40% of image, shrinks body. Run on renders, never on photos. |
| `proportion_fix_pet` | Pet variant — *keeps* natural head size, sturdy standing pose. |
| `fix_spectacles` | Makes glasses black and slightly thick. |

**Quality (`-q`) — the cost control.** Default and correct choice is `medium`. `high` costs roughly
3–4× more, and every pixar job is **two** passes, so `high` everywhere means four top-tier
generations per person. Reserve `high` for the single final approved pose.

| Flag | Meaning |
|---|---|
| `-s/--style` | style key above (default `funko` — override it) |
| `-q/--quality` | `low` \| `medium` \| `high` (default `medium`) |
| `-v/--variants` | options per image (default 1; use `2` when the client wants choices) → `<name>_v1.png`, `_v2.png` |
| `-e/--extra` | text appended to the prompt, e.g. `-e "red saree with gold border"` |
| `-o`, `-n`, `-w` | output dir, limit, workers |

All scripts are **idempotent**: an existing output PNG is skipped. To regenerate one variant,
delete that PNG first.

### 3.2 Pass 2 — the proportion fix (required, not optional)

```bash
python3 scripts/generate_render.py projects/$NAME/renders -o projects/$NAME/renders_fixed \
  -s proportion_fix -q medium
```

The base `pixar` render comes out too realistically proportioned to read as a figurine. This pass
enlarges the head to ~40% of the image. **For pixar this is a required step**; skip it only for
pets, which use `-s proportion_fix_pet` instead.

`renders_fixed/` is what ships. `renders/` is an intermediate.

### 3.3 Look at the output before building the PDF

Actually open each PNG in `renders_fixed/` and check:

- head clearly oversized (~40% of the frame)
- likeness to the source photo preserved
- clothing colours correct
- no stray text, logos, watermarks or an invented base/plinth

### 3.4 Review PDF

```bash
python3 scripts/make_review_pdf.py projects/$NAME/nobg projects/$NAME/renders_fixed \
  -o projects/$NAME/review.pdf \
  --source-dir projects/$NAME/input \
  --title "Pixar-Style Figurine Render - Review"
```

Before/after layout; `_vN` variants are detected automatically and presented as Option 1, Option 2,
…; originals go on the title page. Built from `renders_fixed`, **not** `renders`.

Send the PDF, ask which option to take forward.

### 3.5 Editing an approved render

Two routes. Choosing the wrong one is a common and visible mistake.

**Targeted, local edits** — a pointed change to one small region (remove a tikka, blacken glasses):
use a light editing model. Keep the instruction narrow and forbid collateral change.

```python
import fal_client, requests
from pathlib import Path

url = fal_client.upload_file("path/to/approved.png")
result = fal_client.subscribe("openai/gpt-image-2/edit", arguments={
    "prompt": "Remove the tikka from the forehead. DO NOT CHANGE ANYTHING ELSE.",
    "image_urls": [url], "quality": "low", "output_format": "png",
})
Path("output.png").write_bytes(requests.get(result["images"][0]["url"], timeout=120).content)
```

**Whole-image transformation** — restyling, or converting to a printable look: use the full
`gpt-image-2` edit path (i.e. `generate_render.py` with a style).

> ⚠️ **Always branch a new edit off the pristine approved image, never off a previous edit.**
> Chained edits degrade fast — the image goes visibly "deep fried" after two or three passes.

---

## ⛔ THE APPROVAL GATE

**Do not run any Tripo command until a human has approved a specific render.** Tripo spends
credits; image generation does not. If you are not certain which render is approved, stop and ask.

Move the chosen file(s) into `projects/$NAME/approved/`. That folder is the sole input to Stage 3.

---

## 4. Stage 3 — 3D generation

Two different paths. **Pick before you spend credits, because they are different Tripo calls, not
a post-processing step you can bolt on later.**

| You want | Path | Tripo calls |
|---|---|---|
| A plain, single-colour print | 4.1 | 1 (`image_to_model`, untextured) + convert |
| An N-filament coloured print | 4.2 | 2 (`image_to_model` **textured** + `convert_model`) |

### 4.0 Height conventions

- **Default: 120 mm.**
- **Couples: man 120 mm, woman 110 mm** — so the pair reads as proportionate side by side.
- `--height` applies per run, so run each person separately when heights differ.

### 4.1 Single-colour path

```bash
python3 scripts/image_to_3d.py projects/$NAME/approved -o projects/$NAME/models --height 120
```

Submits `image_to_model` with `texture=False, pbr=False` (model version `v3.1-20260211`), converts
to 3MF, downloads, then scales the mesh so its **Z extent** equals `--height` mm.

For a couple, split the inputs:

```bash
python3 scripts/image_to_3d.py projects/$NAME/approved/man   -o projects/$NAME/models --height 120
python3 scripts/image_to_3d.py projects/$NAME/approved/woman -o projects/$NAME/models --height 110
```

Flags: `-o`, `--height` (default 120), `-n`.

### 4.2 Coloured path — two Tripo calls off one task

```bash
python3 scripts/gen_textured_for_color.py projects/$NAME/approved/<n>.png projects/$NAME/models
```

Positional arguments only: `<image> <out_dir>`. One script, two calls:

1. **`image_to_model`** with `texture=True, pbr=False` → `<n>_textured.glb`, the **colour source**.
   Its geometry is Tripo's raw pre-repair mesh — many shells, thousands of open edges — and is
   unprintable. `pbr=False` is deliberate: PBR bakes specular and lighting into the texture and
   makes flat colour quantisation much harder.
2. **`convert_model`** with `format=3mf, texture=True, original_model_task_id=<same task>` →
   `<n>_geometry.3mf`, the repaired, **watertight, single-body** geometry. It arrives flat grey
   `#666` — colour does not survive into the 3MF.

**Both halves are required, and they must come from the same model task.** That shared parentage is
what puts them in the same coordinate frame, which is the entire basis of the Stage 4 fusion.

Implementation details worth preserving if you reimplement this:

- `format: glb` on `convert_model` returns **HTTP 400**. It must be `3mf`.
- Every task id is written to `<out_dir>/<stem>_tasks.json` **before polling starts**, and re-used
  on a re-run. Tripo has no task-listing endpoint, so a task id that never reached disk is a
  paid-for orphan you cannot recover. A killed terminal or client timeout therefore costs nothing —
  re-run the same command and it resumes polling the task you already paid for.
- Terminal statuses to stop polling on: `failed`, `failure`, `cancelled`, `banned`, `expired`,
  `unknown`. `expired` is easy to miss — Tripo reports `progress=100` with empty output and
  `consumed_credit=0`; omitting it polls a dead task forever.
- Task timeout is 3600 s. A two-figure sculpture legitimately runs past 15 minutes.

Run several models' Tripo jobs in parallel in the background if you have a batch.

---

## 5. Stage 4 — Colouring

Three colouring strategies exist. They differ in **what unit the colour decision is made on**.

| Approach | Decides colour per | Strong at | Weak at | Extra credits |
|---|---|---|---|---|
| **`colorize_3mf.py`** (default) | **vertex** | fine detail — hair, brows, moustache | shading bleeds into black | 0 |
| **`segment_paint_3mf.py`** (block) | **geometric part** | flat regions, clean seams | drops features with no geometry | 40 |
| **`split_painted_3mf.py`** | — (reuses existing paint) | fitting a slot budget | not a colouring tool at all | 30–40 |

### Choosing

```
Start with colorize_3mf.py (free).
├── Result looks right?                                   → ship it
├── Dark creases going black (chin, armpits, folds)?      → add --black-chroma 8   (free, fixes it)
├── Light rim along every hairline/brow/eye?              → add --open "#<lightest>=6"
├── Grey hair snapping to a garment colour?               → add --color-space lab --luma-weight 0.35
└── You specifically want flat, geometric colour blocks
    for their own sake?                                   → segment_paint_3mf.py (40 credits)
```

> **The free knob usually wins.** Measured on the same model: `colorize_3mf.py --black-chroma 8`
> alone reached 5.4% black / 10.4% white; the 40-credit block-colour hybrid reached 5.3% / 10.1%.
> If the complaint is just "the shadows went black", **do not pay for segmentation** — EXP-022.

### 5.1 Choose the palette

N filament hex codes, where N is the colour budget (i.e. the printer's filament slots).

Method: seed with k-means over the source PNG with the white background dropped, then **clean up by
eye**. Raw cluster means come back shading-averaged and muddy (`#7b260c`, `#c17535`) and make poor
filament choices. Aim for saturated, filament-like colours.

Spend the budget on **regions, not fidelity to every detail**. A 5-colour human figure typically
wants: skin / hair-and-dark / two garment colours / metallic gold. If something in the reference has
no slot left (white text on a flag, say), **state that explicitly in the handoff** rather than
silently dropping it.

**Preflight check — sort the palette by Lab L.** If the gap between black and the next-lowest colour
exceeds ~30 L, expect shadow bleed into black. One failing model ran 9.3 → 52.6, a 43-point empty
band, and put 14.6% of faces in black. A palette with no gap over 24 never bled. Saturated dress and
near-white/near-black subjects are naturally immune, which is why animal models always looked
perfect and humans in muted clothing did not.

### 5.2 Default path — per-vertex colouring

```bash
python3 scripts/colorize_3mf.py projects/$NAME/models/<n>_textured.glb \
  --geometry projects/$NAME/models/<n>_geometry.3mf \
  -o projects/$NAME/models/<n>_colored.3mf \
  --palette "#1B3C9E,#B81E1E,#D9A128,#E8B98F,#14100E" --height 120 --obj
```

What it does, in order:

1. Sample the GLB's texture → per-vertex RGB.
2. Reorient Y-up → Z-up; scale to `--height` on Z; centre X/Y; sit the model on Z=0.
3. Load the watertight `--geometry` mesh and apply the **identical** normalisation.
4. KDTree nearest-vertex transfer of colour from GLB onto the watertight mesh (measured ≈0.000 mm —
   lossless, because they share a coordinate frame).
5. Snap each vertex to the nearest palette colour.
6. Face colour = majority vote of its three vertices.
7. Write `<m:colorgroup>` per-triangle indices, plus OBJ/MTL.

**Always pass `--obj`.** OBJ+MTL gives the crispest face-colour import in Bambu Studio.

**Encoding:** `--encoding colorgroup` is the default and is what Bambu actually reads.
`basematerials` **does not show colour in Bambu Studio** — do not use it for a colour deliverable.
(The one exception, from a different product line: `basematerials` plus a lazy union is what
produces *separate objects per colour* for keychain-style exports.)

#### Tuning knobs — which one, and when

Start plain. Add a knob only when the Stage 5 verification render or the printed face distribution
shows a region going to the wrong colour.

| Symptom | Knob | Why it works |
|---|---|---|
| Hues far apart, already looks right | *(nothing)* | Default RGB is fine — e.g. blue/red/gold/skin/black |
| Shaded light region bleeds into a warm colour (white → gold) | `--color-space lab --luma-weight 0.35` | Down-weights lightness so hue/chroma decides; shadow stops mattering |
| **Dark creases (chin, armpits, inner legs, folds) going black** | `--black-chroma 8` | Gates the darkest slot on chroma. **The single most common defect on human models** |
| **Light rim along every hairline / brow / eye** | `--open "#<lightest>=6"` | Morphological opening: deletes colour bands thinner than 12 faces |
| Light body + dark detail (white horse, black mane) speckling between them | `--dark-below <L> --color-space lab` | Hard luminance floor: below L → darkest colour, the rest snap among the others |
| Feet or base painted the wrong colour | `--floor-color <hex> --floor-frac 0.05` | Forces the bottom band |
| Grey hair snapping to a mid-tone garment colour | `--color-space lab --luma-weight 0.35` | In RGB, grey hair is genuinely nearer teal than white |

Full flag list: `-n/--n-colors` (default 5, used when no `--palette`), `--palette`, `--height`,
`--fit-sample` (default 40000), `--color-space {rgb,lab}`, `--luma-weight` (default 1.0),
`--dark-below L`, `--black-chroma` (default 0.0), `--open "#HEX=N"` (repeatable), `--floor-color`,
`--floor-frac` (default 0.05), `--encoding {colorgroup,basematerials}`, `--obj`,
`--up-axis`/`--geometry-up-axis` (`auto`|`x`|`y`|`z`), `--preview` (**see the trap in §6.1**).

#### Why shadows go black — the mechanism

Tripo bakes ambient occlusion into the texture. Shading is **multiplicative**, so it drives
lightness *and chroma* toward zero — aiming every shaded pixel straight at the black centroid. On
one model that put **14.6% of faces in black**, of which 62% was shaded teal and skin, not anything
actually black.

`--black-chroma 8` gates the darkest slot on the discriminator that separates the two cases: real
black sits at chroma ~0–1, while shaded garments retain chroma 8–30. It took black to **5.4%** and
cost nothing.

> ⚠️ **`--luma-weight` cannot fix this**, and makes it marginally worse (14.5% → 14.7%). Black sits
> at chroma 0, so down-weighting lightness *helps* it capture desaturated shadow. Use `--luma-weight`
> for the other bug (grey hair → garment colour). EXP-022.

#### Why there's a light rim on every boundary — and why only a spatial fix works

On glossy source art expect a white/cream band tracing every hairline, eyebrow, eye and ear. It
looks alarming in Bambu but it is **not a quantisation mistake**. Two upstream causes: a ~2K texture
on a 1.5M-face mesh is ~3 faces per texel, so filtering blends across every seam; and the pixar
render output is glossy, so baked specular rims on dark hair read as genuinely white albedo.

Because those fringe pixels really *are* light and neutral, **no colour-space or weighting knob
touches this.** It is spatial and needs a spatial fix:

```bash
  --open "#F0E9DC=6"      # the lightest palette slot, radius 6
```

Erode 6, dilate 6 back inside the original region: anything **thinner than 12 faces** disappears,
while thicker regions keep their exact boundary. Measured on one model: white components 518 → 31,
tiny ones 424 → 0, with the onesie, teeth and all four eyes intact.

It removes what is **thin**, not what is **small**. That distinction is what makes it safe on eye
whites — and why a min-component-size threshold is the wrong tool.

> ⚠️ **Do not try a majority filter.** It assumes a one-face fringe. Measured on a 10-face-wide
> band, it left white at 312,165 faces (from 312,312) and made components *worse*: 842 → 1777.
> EXP-023.

Fringe wider than 12 faces survives; raising the radius starts eating real features. If boundary
crispness matters more than fine detail, that is the case for block colouring (§5.3).

#### Picking `--dark-below`

Histogram the Lab L of low-chroma vertices, put the threshold in the valley between the two modes:

```python
lab = srgb_to_lab(vcol); L = lab[:, 0]; C = np.hypot(lab[:, 1], lab[:, 2])
np.histogram(L[C < 12], bins=20, range=(0, 100))   # find the gap
```

One cleanly bimodal model had black at 10–20 and white at 75–90 with only ~4% between → threshold 20.

> ⚠️ **`--dark-below` snaps the leftovers in whatever `--color-space` you passed.** In RGB, a
> mid-grey is nearer `#C4201E` than white — at `--dark-below 15` a white horse's entire mane came
> out **red**. **Always pair `--dark-below` with `--color-space lab`.**

### 5.3 Alternative — block colouring (one flat colour per part)

Makes the colour decision **once per Tripo segment** instead of once per vertex. Major forms (cap,
shirt, legs, glasses, shoes) come out as clean flat blocks with boundaries on real geometric seams.
Texture-scale detail is deliberately discarded.

Requires Stage 4.2 output (`_textured.glb` + `_geometry.3mf`). Costs one `mesh_segmentation` call:
**40 credits, ~50 s**, cached in `seg_cache/` so re-runs with different palettes are free.

**Hybrid mode — usually what you want.** Flattens only parts that are ≥95% homogeneous; inside the
rest it snaps per-vertex with black chroma-gated. Keeps hair and brows *and* kills the bleed:

```bash
python3 scripts/segment_paint_3mf.py projects/$NAME/models/<n>_textured.glb \
  --geometry projects/$NAME/models/<n>_geometry.3mf \
  -o projects/$NAME/models/seg/<n>_blockcolor.3mf \
  --palette "#2C8B85,#DDA070,#1A1A1A,#F0EFEA" --height 150 \
  --granularity detailed --mixed-frac 0.95 --black-chroma 8 \
  --color-space lab --luma-weight 0.35 --obj
```

**Strict block** — `--mixed-frac 0`: every part one flat colour, maximum flatness, no per-vertex
anywhere.

Measured on one 150 mm, 4-filament, 19-part model:

| | black | white | teal | skin |
|---|---|---|---|---|
| per-vertex `colorize_3mf` | **14.6%** | 8.5% | 50.1% | 26.8% |
| strict block | 3.9% | **2.5%** | 60.5% | 33.1% |
| **hybrid** | **5.3%** | **10.1%** | 57.5% | 27.1% |

Black at 14.6% was mostly shading bleed, not glasses. Strict block killed it — and took the hair
with it. Hybrid gets both.

#### The limit you must state up front

**Strict block drops any feature that has no geometry of its own.** On one model the segmentation
gave separate parts for glasses, ears, nose, eyebrows and each shoe — but the whole cranium and face
came back as **one part with the hair fused in**. Flat-filling put white at 2.5%, all of it at
collar height; the hair, moustache and brows went skin-coloured. (Measured, not guessed: white faces
sat only at z/H 0.5–0.8.)

No per-part override rescues this — the hair is not a part. Only the per-vertex fallback (hybrid)
gets it back. The same applies to logos, flag text and printed graphics: those are texture, not
geometry. **Say so in the handoff rather than shipping a bald figurine.**

#### Hand-painting from a parts map

```bash
  --parts-map projects/$NAME/models/seg/<n>_parts_map.3mf
```

Writes a 3MF with one distinct colour per part, plus a printed index / face-count / z-range table.
Render it, read the indices, then force any part:

```bash
  --part 10=#F0EFEA --part 6=#1A1A1A
```

Overrides run last and beat everything. A colour not already in the palette is **appended as a new
slot** — watch the filament count.

#### Block-colour traps

- **Tripo returns parts renormalised into a unit box**, while your mesh is in mm. Map back with
  **one global affine** (`make_transform` from `split_painted_3mf.py`); per-part transforms would
  inflate each part. Skip it and every part collapses near the origin, the label map degenerates,
  and the tool **silently emits exactly the per-vertex result.** Tell-tale: `100.00% unclaimed ->
  nearest neighbour` and `0.0% of faces differ`. A healthy run reports well under 0.1% unclaimed.
- **Still pass `--color-space lab --luma-weight 0.35`.** This tool defaults to RGB, where grey hair
  is nearer teal than white; without it brows and moustache go teal even in hybrid mode.
- **`--granularity detailed`.** (An older finding that the API exposes no granularity control is
  **obsolete** — that was the v2 API; v3 `/mesh/segment` takes `segmentation_granularity`.)
- **Never call `mesh_completion` / `quick_cap` here.** Nothing is ever split: the segmentation is
  used only as a *face label map* onto the original mesh, which is never modified. There is nothing
  to close and nothing to recombine. That call belongs to Stage 6 and would waste 30 credits.

Flags: `--geometry` (required), `-o` (required), `--palette` (required), `--height` (required),
`--granularity {simple,balanced,detailed}` (default `detailed`), `--mixed-frac` (default 0.70),
`--black-chroma`, `--color-space`, `--luma-weight`, `--part IDX=#HEX` (repeatable), `--parts-map`,
`--cache`, `--obj`, `--encoding`, `--up-axis`/`--geometry-up-axis`.

---

## 6. Stage 5 — Verification (never skip)

```bash
python3 scripts/render_3mf.py projects/$NAME/models/<n>_colored.3mf \
  -o projects/$NAME/models/<n>_views.png
```

Parses the shipped file's per-triangle `p1` indices against its own `<m:colorgroup>` and renders it
from 5 angles with a real depth test. **This is what the slicer will show.** Look at it, and compare
against the approved render.

Flags: `--angles` (default `0,45,135,180,270`), `--width` (460), `--height` (600).

Also read the **face distribution percentages** the scripts print — they catch bleed numerically
before you can see it. A necklace has no business being 12% of faces; one was, because a shadowed
white belly was leaking into gold. Lab luma 0.35 brought it to 6.5%.

### 6.1 ⚠️ The `--preview` trap

**Never sign off on colour using `colorize_3mf.py --preview`.**

It uses a point-splat renderer with a weak occlusion test. Occluded back geometry punches through
onto **front-facing** surfaces and fakes heavy salt-and-pepper speckle that **is not in the model**.

Tell-tale: front view speckled, side view clean **in the same PNG**, and the speckle doesn't move no
matter what you change. Several tuning runs have been burned on this. Use `render_3mf.py`. EXP-020.

### 6.2 Structural verification

```bash
python3 scripts/verify_3mf.py <file>.3mf        # accepts multiple files
```

Checks zip entry order, `<build>` items, and performs an **independent `trimesh.load()`**, plus
geometry and filament checks.

**Checking the triangles is not enough.** What places a model on the plate is the `<build>` item,
not the mesh — a file can have every vertex correct and still open blank. `verify_3mf.py` exists
because two parts shipped blank after passing every triangle-level check.

**Do not substitute your own parser.** A parser written to read the mesh will happily read a file
with no build items and report it fine. That is precisely how the blank files shipped.

### 6.3 Final mesh sanity check

```python
import trimesh
from collections import Counter

s = trimesh.load(path, process=False)     # process=False — as authored
m = s.to_geometry() if isinstance(s, trimesh.Scene) else s
c = Counter(map(tuple, m.edges_sorted))
# check: extents vs target height, m.is_watertight, m.body_count, edge valences, colour count
```

Load with **`process=False`**. `process=True` re-welds vertices and will report false
non-watertightness — and can actually cause it. That is what the `--geometry` fusion approach was
introduced to avoid.

> **Do not audit Tripo's geometry beyond this.** Across one three-model set, `convert_model` gave 2
> strictly watertight meshes and 1 with a 0.17 × 0.008 × 0.003 mm sliver hole — orders of magnitude
> below a 0.4 mm nozzle, and Bambu auto-repairs it on import. Chasing sub-nozzle mesh defects has
> never once improved a print. **Every real defect in this pipeline has been in the colour pass.**

---

## 7. Stage 6 — Splitting (only when colours exceed printer slots)

For a model that is **already coloured and hand-cleaned** but needs, say, 5 filaments on a 4-slot
printer. Splitting into semantic parts means no single part needs the whole palette — and the paint
carries over face-by-face, so **nothing is repainted**.

This is not a colouring tool. If the model isn't coloured yet, go to Stage 4. If you want fewer
colours by merging similar ones, that's a palette change — re-run `colorize_3mf.py` with a smaller
`--palette` instead of splitting.

### 7.1 Why it works at all

Three measured facts (EXP-021):

1. Bambu stores `paint_color` as a **per-triangle attribute on the unmodified mesh** — attribute
   count == face count, vertex count unchanged. Colour is just an array indexed by face.
2. Tripo `mesh_segmentation` is a **lossless partition, not a resample** — face count −0.03%,
   vertex count *rises* (boundary vertices duplicated into both parts), and 99.90% of part vertices
   land within 1e-6 of an original.
3. Therefore a centroid KDTree from part faces back to source faces transfers paint at **0.000 mm**.

~97% of faces inherit verbatim. The remaining ~3% is new interior cap geometry, which takes its
nearest neighbour's code and is never visible.

### 7.2 ⚠️ Convert bare output to a real Bambu project first

**The input must be a real Bambu project, not a bare 3MF.** Stage 4 output is bare: its mesh and its
`<build>` items live in the same `3D/3dmodel.model`. The splitter clones the source project and
swaps the new mesh into `obj_entry` — on a real project that's `3D/Objects/object_1.model`, with the
`<build>` items safely separate in `3D/3dmodel.model`. On a bare 3MF, `obj_entry` **is** the
build-bearing file; it gets replaced by a mesh with an empty `<build/>`, and Bambu opens the result
on a blank plate with "no geometry data".

```bash
python3 scripts/colorgroup_to_painted.py <colored>.3mf -o <colored>_painted.3mf
```

The mesh is copied verbatim; only the colour encoding and the project shell change. Flags:
`-o` (required), `--template`, `--name`.

The splitter now hard-stops on bare input and prints this command rather than producing the broken
file. Two parts shipped blank before it did. What let them through review: the mesh really is in the
file, so every triangle-level check passes — face counts, watertightness, filament inventory, even a
render made by re-parsing the output. Only a slicer notices. `trimesh.load()` also notices
(`KeyError: 'world'`, because it walks the build graph and finds nothing placed) — **that error is
the tell, not a quirk of trimesh, and must never be waved away.**

### 7.3 Two passes

```bash
# pass 1 — segment, close, and report what came back
python3 scripts/split_painted_3mf.py projects/$NAME/models/<painted>.3mf \
    -o projects/$NAME/models/split

# pass 2 — group the parts and write them out
python3 scripts/split_painted_3mf.py projects/$NAME/models/<painted>.3mf \
    -o projects/$NAME/models/split \
    --group HEAD=0 --group BODY=1,2,3 --sweep HEAD=1C --sweep BODY=4
```

Pass 1 prints each part's face count and filament inventory so **you** choose the grouping. Every
Tripo step is cached in the output dir, so **pass 2 is free**.

**Identify the parts before grouping.** Parts are indexed largest-first, so `part_0` is *usually*
the head-and-hair mass — but check rather than assume: on one model `part_0` was the body and
`part_1` the head, with a flag and staff coming back as their own parts. Print each part's z-range
and render them in flat distinct colours; it takes one pass and tells you immediately which blob is
the head. Guessing from face count alone will get it wrong.

`--sweep NAME=code` reassigns stray paint codes inside a group to their nearest neighbour. **You
almost always need it**: segmentation boundaries drag a little of the neighbour's colour across
(5,810 black hair faces once landed on a body). Without sweeping, the part still demands that
filament for 1% of its faces and **the whole exercise fails**.

`--single-file` writes **one** 3MF holding every group as its own object, laid out side by side on
the plate and each sitting on z=0, instead of one file per group. Bambu project settings (filament
palette included) carry over either way. Use it when the client wants one file to pass around; use
separate files when they'll print parts on different days with different spools loaded.

Flags: `-o/--out` (required), `--granularity {simple,balanced,detailed}` (default `simple`),
`--group NAME=idx,idx` (repeatable), `--sweep NAME=code` (repeatable), `--remap` (repeatable),
`--drop-detached MM`, `--single-file`.

### 7.4 Choosing the split

Find a grouping where **every group is within the slot budget**. A union of 5 colours across two
parts is fine — what matters is that no *single* part exceeds the slot count. For a figurine the
natural line is **head/hair vs everything else**: hair is one huge single-colour blob and the
garments are another cluster.

**The split does not always reduce the count — say so when it doesn't.** It works when a colour is
concentrated in one mass. On a model whose red/gold/black/blue/skin were spread across robe, flag
and staff, the head came down to 4 but the body stayed at 5, and no regrouping fixed it (flag and
staff each needed 5 on their own). When that happens, the honest answer is that the model needs a
**palette change** instead: merge two near-identical filaments and re-colorize.

Corollary, learned the hard way: **a split only pays off if a HALF drops below the slot count.**
Build the groups and measure before declaring a split either necessary or unusable.

**Do not reach for a horizontal cut plane.** On one model every plane left 5 colours on one side,
because the hair hung to waist height. The split has to be **semantic**.

### 7.5 Closing the parts — `quick_cap`, not PyMeshFix

Segmented parts come back as **open surface patches**. Close them with Tripo v3 `/mesh/complete` in
`completion_mode: quick_cap` ("seal open boundaries without AI generation").

Measured against local PyMeshFix on the same four parts:

| part | `quick_cap` | PyMeshFix |
|---|---|---|
| head 900k | watertight, **0.0007 mm** drift | watertight, 0.0002 mm |
| skirt 496k | watertight, **0.0037 mm** | watertight, 0.0117 mm |
| torso 66k | watertight, **0.0016 mm** | **5.6 mm — deleted 8,371 faces** |
| hem 19k | watertight, **0.029 mm** | **7.5 mm** |

PyMeshFix competes only on big parts and **mangles small ones**. Keep it as a fallback only.

**Never use `ai_completion`** (EXP-018): it resamples the entire surface and still doesn't close the
parts.

### 7.6 ⚠️ The rank-matching trap

Paint codes are **slot indices, not colours**. Do **not** guess which code is which colour by
matching face-area percentages against whatever palette you used at colorize time — **the client
will have repainted.** On one model they had swapped gold for cream and moved regions around;
rank-matching rendered the lehenga gold and the face pink, and it looked plausible enough to nearly
ship.

Read the truth out of the file:

```python
cfg = json.loads(z.read("Metadata/project_settings.config"))
cfg["filament_colour"]   # ['#1A1611', '#BE2F4E', '#EDA468', '#F792A5', '#FDFEF2']
```

Codes map monotonically to slots: `4`, `8`, `0C`, `1C`, `2C` → slots 1..5.

**Keep the codes and the palette exactly as they are** when writing the parts. Remapping to
"compact" a part down to slots 1–4 risks silently swapping colours for zero benefit — the slicer
only consumes the filaments actually referenced. Each part simply leaves one slot unused.

### 7.7 Two mapping bugs that will bite you

Both produce output that looks superficially fine:

- **`scene.geometry` returns parts in *local* frames.** You must apply the `scene.graph[node]`
  transforms, or every part sits at the origin and the colour match is nonsense.
- **Compute the part-space→mm affine once, globally.** Per-part centring re-scales each part to the
  full model; the tell is every part reporting the whole z-range and a ~17 mm match error.

**The health check is the match error. It must read 0.000 mm mean and max.** Anything else means the
alignment is wrong — stop and fix it rather than accepting a fuzzy colour transfer.

### 7.8 Never write to the client's painted file

Work on a copy. Verify with `md5 -q` before and after, and **say so in the handoff**. That file
contains hand-cleanup that cannot be regenerated.

---

## 8. Handoff checklist

Run `verify_3mf.py` on **every** file, every time, then report per model or part:

- [ ] file path
- [ ] height and W×D×H
- [ ] colour/filament count, **with the hex list** so they load the right spools
- [ ] watertight / open edges / body count
- [ ] face distribution percentages
- [ ] the `<n>_views.png` verification render, attached
- [ ] **any deviation from the approved art**, called out explicitly:
      - a colour the budget couldn't cover
      - a feature the block pass dropped (hair, logos, printed text)
      - **any surface Tripo invented** — it fabricates back faces it cannot see; one model's flag
        came out blue in front and red behind
- [ ] for splits: cap faces invented (and that they're interior); stray faces swept and from which
      colour; source md5 unchanged; any part with `bodies > 1`
- [ ] **which checks you actually ran** — and say plainly if you have not opened the file in a
      slicer

On `bodies > 1`: merged groups have one shell per member. They abut on their shared cut curve and
slice as one mass, but Bambu will display them as separate parts. This is expected — say it rather
than treating it as a defect. Parts keep the source coordinate frame, so loading all of them
reassembles the model exactly.

Also write `projects/<slug>/README.md` with the chosen palette, the exact commands used, and any
per-model tuning. It is the only place that information survives.

---

## 9. Consolidated trap catalogue

The compressed version of everything above. Each line cost real time or real credits.

**Process**
1. **Never spend Tripo credits before a human approves a render.** Renders are cheap; 3D is not.
2. **Default `-q medium` for renders.** `high` is 3–4× and every pixar job is two passes.
3. **Branch every edit off the pristine approved image.** Chained edits go "deep fried".
4. **Check for uncommitted work before building a new tool.** Look at the other skills, then
   `git status` and `git worktree list`. Two tools were reinvented badly in a worktree while
   working versions sat uncommitted in the main checkout.

**Generation**
5. **`pbr=False`** on the textured call — PBR bakes lighting in and defeats flat quantisation.
6. **Both Tripo halves must come from the same model task**, or they don't share a coordinate frame.
7. **`convert_model` with `format: glb` returns HTTP 400.** Must be `3mf`.
8. **Write task ids to disk before polling.** Tripo cannot list tasks; an unsaved id is paid-for and
   unrecoverable.
9. **Treat `expired` as terminal** — it reports `progress=100` with empty output.

**Colour**
10. **`--black-chroma 8` on every human model.** Shading is multiplicative and aims shadows at the
    black centroid. Preflight: a Lab-L gap >30 above black predicts bleed.
11. **`--luma-weight` cannot fix shadows-going-black** and makes it slightly worse.
12. **The light rim on hairlines is spatial, not chromatic.** Only `--open` touches it.
13. **Never a majority filter** for fringe — measured worse on both counts.
14. **`--dark-below` requires `--color-space lab`.** In RGB, mid-grey snaps to red.
15. **Try the free `--black-chroma` before paying 40 credits for segmentation.** Nearly identical
    result.
16. **Strict block colour drops anything without its own geometry** — hair, logos, printed text.
    Use hybrid (`--mixed-frac 0.95`), and disclose what's lost.
17. **Map segmentation back with one global affine.** Per-part inflates; skipping it silently
    degrades to the per-vertex result.
18. **`--encoding basematerials` shows no colour in Bambu.** Use `colorgroup`, and pass `--obj`.

**Verification**
19. **Never sign off with `colorize_3mf.py --preview`** — it fakes speckle that isn't in the model.
20. **Run `verify_3mf.py`, never your own parser.** Triangles can all be correct while the file
    opens blank, because placement lives in `<build>`.
21. **`trimesh.load()` raising `KeyError: 'world'` means the build graph is empty.** Never wave it
    away.
22. **Load with `process=False`.** `process=True` invents non-watertightness.
23. **Don't chase sub-nozzle mesh defects.** Bambu auto-repairs them; every real defect here has
    been in colour.

**Splitting**
24. **Convert bare 3MF → Bambu project first** (`colorgroup_to_painted.py`), or parts open blank.
25. **`--sweep` is effectively mandatory** — unswept strays keep the part on the full palette.
26. **Read the palette out of `Metadata/project_settings.config`. Never rank-match it.**
27. **`quick_cap`, never `ai_completion`, never PyMeshFix on small parts** (it deleted 8,371 faces).
28. **Apply `scene.graph` transforms**, and compute the affine **once, globally**. Match error must
    read 0.000 mm.
29. **No horizontal cut planes.** The split must be semantic.
30. **A split only pays if a *half* drops below the slot count.** Build the groups and measure.
31. **Never write to the client's painted file.** Copy, and prove it with md5.

---

## 10. Script reference

| Script | Service | What it does |
|---|---|---|
| `extract_people.py` | fal.ai Moondream2 | Detects people in group photos, crops each individually |
| `remove_bg.py` | fal.ai BiRefNet v2 | Removes background, composites on white, crops, pads to square |
| `generate_render.py` | fal.ai GPT-image-2 | Styled figurine renders, variants, proportion fix, touch-ups |
| `make_review_pdf.py` | local (Pillow) | Before/after PDF with variant columns, source photo on title page |
| `detect_spectacles.py` | fal.ai | Detects glasses for render touch-ups |
| `image_to_3d.py` | Tripo3D v2 | **Single-colour path**: render → 3MF, scaled to target height |
| `gen_textured_for_color.py` | Tripo3D v2 | **Coloured path**: textured GLB (colour) + watertight 3MF (geometry) |
| `colorize_3mf.py` | local | Fuses those two into an N-filament 3MF (per-vertex decision) |
| `segment_paint_3mf.py` | Tripo3D v3 | Block colouring: one flat colour per geometric part |
| `colorgroup_to_painted.py` | local | Bridge: bare colorgroup 3MF → real Bambu project with `paint_color`. **Required before splitting** |
| `split_painted_3mf.py` | Tripo3D v3 | Splits a painted 3MF into parts, carrying paint over |
| `render_3mf.py` | local | Renders a coloured 3MF as the slicer shows it — **the** colour verification tool |
| `verify_3mf.py` | local | Structural check: zip order, `<build>` items, independent load, geometry, filaments |
| `glb_to_textured_3mf.py`, `segment_colorize.py`, `texture_experiments.py` | — | Earlier experiments; not part of the current flow |

**Common flags across scripts:** `-n/--limit N` (first N images), `-w/--workers N` (default 5),
`-o/--output-dir`. All are **idempotent** — existing outputs are skipped, so delete a file to
regenerate it.

---

## 11. Quick reference — the whole pipeline in one block

```bash
cd figurines
set -a; source .env; set +a
NAME=myjob

# ── Stage 1: photo prep ────────────────────────────────────────────────
mkdir -p projects/$NAME/input && cp ~/Downloads/photo.jpg projects/$NAME/input/
python3 scripts/extract_people.py projects/$NAME/input -o projects/$NAME/extracted   # group only
python3 scripts/remove_bg.py      projects/$NAME/input -o projects/$NAME/nobg

# ── Stage 2: pixarification ────────────────────────────────────────────
python3 scripts/generate_render.py projects/$NAME/nobg -o projects/$NAME/renders \
  -s pixar -q medium -v 2
python3 scripts/generate_render.py projects/$NAME/renders -o projects/$NAME/renders_fixed \
  -s proportion_fix -q medium
python3 scripts/make_review_pdf.py projects/$NAME/nobg projects/$NAME/renders_fixed \
  -o projects/$NAME/review.pdf --source-dir projects/$NAME/input --title "Figurine Review"

# ⛔ STOP. Send review.pdf. Wait for approval. Copy the chosen render to approved/.

# ── Stage 3: 3D generation (costs credits) ─────────────────────────────
python3 scripts/gen_textured_for_color.py projects/$NAME/approved/me.png projects/$NAME/models

# ── Stage 4: colour (free, iterate here) ───────────────────────────────
python3 scripts/colorize_3mf.py projects/$NAME/models/me_textured.glb \
  --geometry projects/$NAME/models/me_geometry.3mf \
  -o projects/$NAME/models/me_colored.3mf \
  --palette "#1B3C9E,#B81E1E,#D9A128,#E8B98F,#14100E" --height 120 --obj \
  --black-chroma 8 --color-space lab --luma-weight 0.35

# ── Stage 5: verify (mandatory) ────────────────────────────────────────
python3 scripts/render_3mf.py projects/$NAME/models/me_colored.3mf \
  -o projects/$NAME/models/me_views.png
python3 scripts/verify_3mf.py projects/$NAME/models/me_colored.3mf

# ── Stage 6: split, only if colours > printer slots ────────────────────
python3 scripts/colorgroup_to_painted.py projects/$NAME/models/me_colored.3mf \
  -o projects/$NAME/models/me_painted.3mf
python3 scripts/split_painted_3mf.py projects/$NAME/models/me_painted.3mf \
  -o projects/$NAME/models/split                                    # pass 1: inspect
python3 scripts/split_painted_3mf.py projects/$NAME/models/me_painted.3mf \
  -o projects/$NAME/models/split \
  --group HEAD=0 --group BODY=1,2,3 --sweep HEAD=1C --sweep BODY=4  # pass 2: write
python3 scripts/verify_3mf.py projects/$NAME/models/split/*.3mf
```
