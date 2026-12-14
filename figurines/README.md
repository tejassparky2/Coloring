# figurines: photo → stylised render → 3D model → multi-filament 3MF

This is a pipeline for custom printed figurines. It takes a client photo, makes a stylised render
(fal.ai GPT-image-2), turns the approved render into a 3D model (Tripo3D), and colours the model
into a watertight multi-filament 3MF that Bambu Studio can print.

The full specification, with the reason behind every step, is in
**[docs/WORKFLOW.md](docs/WORKFLOW.md)**. Agent procedures live in [`.claude/skills/`](.claude/skills).
The experiment log is [docs/auto_coloring.md](docs/auto_coloring.md).

```
photo ─► extract/remove bg ─► pixar render ─► proportion fix ─► review PDF
                                                                    │
                                                     ⛔ HUMAN APPROVES A RENDER
                                                                    │
         Tripo: textured GLB + watertight 3MF  (credits; run once per image)
                                                                    │
         colorize_3mf.py  (free; iterate)  ─►  render_3mf.py + verify_3mf.py  (never skip)
                                                                    │
         split_painted_3mf.py  (only if colours > printer slots)
```

## Setup

```bash
cd figurines
pip install -r scripts/requirements.txt
cp .env.example .env            # then fill in FAL_KEY and TRIPO_API_KEY
set -a; source .env; set +a     # in every shell, before running anything
```

## The whole pipeline in one block

```bash
cd figurines && set -a; source .env; set +a
NAME=myjob

# Stage 1: photo prep (fal.ai)
mkdir -p projects/$NAME/input && cp ~/Downloads/photo.jpg projects/$NAME/input/
python3 scripts/extract_people.py projects/$NAME/input -o projects/$NAME/extracted   # group photos only
python3 scripts/remove_bg.py      projects/$NAME/input -o projects/$NAME/nobg

# Stage 2: pixarification (fal.ai), two passes, both required
python3 scripts/generate_render.py projects/$NAME/nobg -o projects/$NAME/renders -s pixar -q medium -v 2
python3 scripts/generate_render.py projects/$NAME/renders -o projects/$NAME/renders_fixed -s proportion_fix -q medium
python3 scripts/make_review_pdf.py projects/$NAME/nobg projects/$NAME/renders_fixed \
  -o projects/$NAME/review.pdf --source-dir projects/$NAME/input --title "Figurine Review"

# ⛔ STOP. Send review.pdf. Wait for approval. Copy the chosen render to projects/$NAME/approved/.

# Stage 3: 3D generation (Tripo; costs credits)
python3 scripts/gen_textured_for_color.py projects/$NAME/approved/me.png projects/$NAME/models

# Stage 4: colour (free; iterate here)
python3 scripts/palette_check.py --image projects/$NAME/approved/me.png -n 5     # seed, then clean by eye
python3 scripts/colorize_3mf.py projects/$NAME/models/me_textured.glb \
  --geometry projects/$NAME/models/me_geometry.3mf -o projects/$NAME/models/me_colored.3mf \
  --palette "#1B3C9E,#B81E1E,#D9A128,#E8B98F,#14100E" --height 120 --obj \
  --black-chroma 8 --color-space lab --luma-weight 0.35

# Stage 5: verify (mandatory)
python3 scripts/render_3mf.py projects/$NAME/models/me_colored.3mf -o projects/$NAME/models/me_views.png
python3 scripts/verify_3mf.py projects/$NAME/models/me_colored.3mf --height 120

# Stage 6: split, only if colours > printer slots (Tripo, then cached)
python3 scripts/colorgroup_to_painted.py projects/$NAME/models/me_colored.3mf -o projects/$NAME/models/me_painted.3mf
python3 scripts/split_painted_3mf.py projects/$NAME/models/me_painted.3mf -o projects/$NAME/models/split --slots 4  # pass 1
python3 scripts/split_painted_3mf.py projects/$NAME/models/me_painted.3mf -o projects/$NAME/models/split --slots 4 \
  --group HEAD=0 --group BODY=1,2,3 --sweep HEAD=1C --sweep BODY=4                                               # pass 2
python3 scripts/verify_3mf.py projects/$NAME/models/split/*.3mf --slots 4
```

Each script prints full usage with `-h`. Every output is idempotent: an existing file is skipped,
so delete it to regenerate.

## Scripts

| Script | Service | What it does |
|---|---|---|
| `extract_people.py` | fal.ai Moondream2 | Detects people in group photos and crops each one |
| `remove_bg.py` | fal.ai BiRefNet v2 | Removes the background, composites on white, crops, pads to square |
| `generate_render.py` | fal.ai GPT-image-2 | Styled renders, variants, proportion fix, touch-ups (`--edit`) |
| `detect_spectacles.py` | fal.ai Moondream2 | Finds who wears glasses, for `-s fix_spectacles` |
| `make_review_pdf.py` | local | Before/after PDF with variant columns, originals on the title page |
| `image_to_3d.py` | Tripo3D | **Single-colour path**: render → 3MF scaled to `--height` |
| `gen_textured_for_color.py` | Tripo3D | **Colour path**: textured GLB (colour) + watertight 3MF (geometry) from one task |
| `palette_check.py` | local | k-means palette seed from a render, plus the Lab-L gap preflight |
| `colorize_3mf.py` | local | Fuses GLB and 3MF into an N-filament 3MF (per-vertex decision) |
| `segment_paint_3mf.py` | Tripo3D | Block colouring: one flat colour per geometric part |
| `colorgroup_to_painted.py` | local | Bare colorgroup 3MF → Bambu project with `paint_color`. **Required before splitting** |
| `split_painted_3mf.py` | Tripo3D | Splits a painted project into parts and carries the paint over |
| `render_3mf.py` | local | Renders a 3MF the way the slicer shows it: **the** colour check |
| `verify_3mf.py` | local | Structural check: zip order, `<build>` items, independent load, geometry, filaments |

Files starting with `_` are shared modules:

| Module | Contents |
|---|---|
| `_color.py` | Lab colour, snapping, k-means |
| `_mesh.py` | loading, orientation, topology |
| `_threemf.py` | 3MF/Bambu I/O, `paint_color` codec |
| `_render.py` | z-buffer renderer |
| `_tripo.py` | Tripo v3 client |
| `_fal.py` | fal.ai helpers |
| `_segment.py` | segmentation helpers |
| `_util.py` | batching |

## Testing without API keys

```bash
bash tests/smoke_test.sh
```

The smoke test builds a synthetic textured figure with baked shadows and a hairline fringe. It
serves that figure from a **fake Tripo v3 server** on localhost (`tests/fake_tripo_server.py`) and
runs Stages 3–6 end to end:

- generate, colour plain and tuned, render, verify
- convert to a Bambu project
- split into separate files and into a single file
- block-colour
- check that an empty-`<build>` file is rejected

It tests this code against Tripo's documented interface. It does not test Tripo or fal.ai
themselves.

## What has and has not been verified

**Verified here (offline):**

- every local tool on synthetic data
- the Tripo client's create / save-id / poll / resume / download flow against the fake server
- the fal.ai scripts' file handling against a stubbed `fal_client`
- the `paint_color` codec: slots 1–18 round-trip, and `4`, `8`, `0C`, `1C`, `2C` are slots 1–5
- the gist's two headline defects reproduce on synthetic data, and both fixes work:
  - `--black-chroma 8` took black from 35.7% to 21.2%
  - `--open` took white regions from 20 to 1

**Not yet verified:**

- **Real API calls.** No real fal.ai or Tripo request was made while building this. Endpoint names
  and fields come from the providers' current docs (fal.ai OpenAPI schemas, developers.tripo3d.ai,
  2026-12). The first real job should be watched.
  - Tripo does not document the up-axis of its GLB, so geometry orientation is auto-detected
    against the GLB and the result is printed.
  - fal does not formally document Moondream2's box format. It is assumed normalised, and
    pixel boxes are also handled.
- **Bambu Studio.** No output has been opened in it. `verify_3mf.py` checks the structure Bambu
  needs, but the gist's rule stands: say plainly in a handoff when nobody has opened the file in a
  slicer.
- **Project settings without a template.** `colorgroup_to_painted.py` without `--template` writes a
  minimal `project_settings.config` (printer X1C, PLA). Pass `--template` with any project saved from
  Bambu Studio for your printer to get exact presets.

## Deviations from docs/WORKFLOW.md

1. **Tripo v3, not v2.** Tripo scheduled the v2 API's shutdown for 2026-10-31.
   - Endpoints: `/v3/files`, `/v3/generation/image-to-model`, `/v3/models/convert`,
     `/v3/mesh/segment`, `/v3/mesh/complete`, `GET /v3/tasks/{id}`.
   - Inputs go in `input`, the version in `model` (`v3.1-20260211`), and the convert format is `3MF`.
   - v3 reports the old `banned`/`expired` as `failed`, and `unknown` is polled for up to 10 minutes
     before giving up.
   - A task-creating POST is never retried after a timeout, because the task may already exist and
     be charged.
   - Segmentation uploads the mesh as a Y-up GLB, since Tripo does not accept 3MF input. The map
     back to millimetres prefers Tripo's returned `normalize_scale` / `normalize_translation` and
     falls back to one global bounding-box affine. The match error is the gate either way.
2. **`requirements.txt` is complete**: it adds `networkx` and `lxml`, which trimesh's 3MF loader needs.
3. **`colorize_3mf.py --preview`** uses the exact z-buffer renderer, so the EXP-020 speckle cannot
   happen. Sign-off is still `render_3mf.py`, because only that reads the shipped file.
4. **`--geometry-up-axis auto`** picks the axis rotation of the 3MF that best matches the GLB
   (format convention preferred) and prints the score. A mean transfer distance above 1% of height
   warns that the two files are not from the same task.
5. **Additions:**
   - `palette_check.py`
   - `generate_render.py --edit`
   - `verify_3mf.py --height/--slots`
   - `split_painted_3mf.py --slots/--allow-match-error`
   - `colorgroup_to_painted.py --plate-center`
   - `gen_textured_for_color.py --texture-quality/--delight`. `--delight` is untested: compare
     before adopting it.
   - The `--remap NAME=FROM:TO` syntax, which the source left undefined.
6. **Pixar/funko prompts** also ask for a matte finish and even lighting, to reduce the baked
   specular and shadow behind the rim and black-bleed defects. This is unmeasured: compare on a
   real job.

## Layout

```
figurines/
├── .env                  # API keys (not committed; see .env.example)
├── scripts/              # the pipeline
├── docs/                 # WORKFLOW.md (spec), auto_coloring.md (experiment log)
├── .claude/skills/       # agent procedures: pixar-figurine-render, figurine-colorize,
│                         #   figurine-blockcolor, figurine-split
├── tests/                # synthetic figure, fake Tripo server, smoke test
└── projects/<slug>/      # one folder per client job (gitignored)
```

Anything worth keeping beyond one job goes into `docs/auto_coloring.md` or a skill, because
`projects/` is gitignored.
