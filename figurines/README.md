# figurines: photo → stylised render → 3D model → multi-filament 3MF

This is a pipeline for custom printed figurines. It takes a client photo, makes a stylised render
(**you, in ChatGPT**, from prompts this repo writes), turns the approved render into a 3D model
(**you, on the Tripo website**, with your subscription credits), and colours the model into a
watertight multi-filament 3MF that Bambu Studio can print.

No script holds an API key or calls an image or 3D API. The scripts do the local work and hand
off the rest:

- **Images**: the script writes a sheet saying which file to attach in ChatGPT, the prompt to paste,
  and what to save each result as. `import_images.py` files the results you bring back.
- **Stage 3 (3D model)**: you generate the model on tripo3d.ai and download a textured GLB plus
  a 3MF (or STL) of the same model. `import_tripo_web.py` checks them and files them. It confirms
  the colour source has colour, the geometry is watertight, and both files are the same model.
- **Tripo segmentation** (block colour, Stage 6 split) and the optional API-credit route for Stage 3
  go through the **Tripo MCP**. The script prints the exact Tripo MCP tool calls it needs and exits
  with code **3**. Claude runs those calls after you confirm the cost, then re-runs the script.

The full specification, with the reason behind every step, is in
**[docs/WORKFLOW.md](docs/WORKFLOW.md)**. Agent procedures live in [`.claude/skills/`](.claude/skills).
The experiment log is [docs/auto_coloring.md](docs/auto_coloring.md).

```
photo ─► prep_photos ─► ChatGPT: pixar render ─► ChatGPT: proportion fix ─► review PDF
                                                                                 │
                                                          ⛔ HUMAN APPROVES A RENDER
                                                                                 │
   tripo3d.ai by hand: textured GLB + 3MF  ─►  import_tripo_web.py  (subscription credits)
                                                                                 │
   colorize_3mf.py  (free; iterate)  ─►  render_3mf.py + verify_3mf.py  (never skip)
                                                                                 │
   split_painted_3mf.py  (only if colours > printer slots; Tripo MCP, then cached)
```

## Setup

```bash
cd figurines
pip install -r scripts/requirements.txt
```

**Tripo, on your Studio subscription credits.** There are two ways, and both end in
`import_tripo_web.py`, which checks the files before Stage 4 uses them:

1. **Tripo Studio MCP**: Claude generates and exports on your Tripo Studio account, using your
   subscription credits.
   - Official server: `https://msapi.tripo3d.ai/mcp`, signed in with your Tripo account, no API key
     ([setup](https://github.com/Tripo-Developer/Tripo-Studio-MCP)).
   - The repo's [`.mcp.json`](../.mcp.json) registers it as `tripo-studio` for Claude Code on your
     computer. Sign in with `/mcp`, select `tripo-studio`, and complete the browser sign-in.
   - Cloud sessions and the Claude app: add it once at claude.ai/customize/connectors (custom
     connector, URL `https://msapi.tripo3d.ai/mcp`), sign in, then start a new session.
   - Per Tripo's credit rules, image-to-3D on v3.5 is about 30 credits, plus texture (2K: about 10),
     and segmentation is about 40. It works on personal accounts only, not Team, and gets no free
     trials or free retries.
2. **By hand on tripo3d.ai**: you generate and download the files yourself.

**Not the developer MCP.** `tripo-cli` (developers.tripo3d.ai) bills API credits, a separate
balance. Earlier versions of this repo used it, and the `_tripo_mcp.py` hand-off scripts
(`gen_textured_for_color.py`, `image_to_3d.py`, and the segmentation steps of
`segment_paint_3mf.py` / `split_painted_3mf.py`) still print `tripo-cli` tool names. **Segmentation
on the Studio MCP** (`tripo_segment_model`, `tripo_complete_model`) is not wired in yet: it will be
adapted once the connected server's real tool schemas can be read.

**ChatGPT.** Any ChatGPT plan that can make images works. No setup.

## The whole pipeline in one block

```bash
cd figurines
NAME=myjob

# Stage 1: photo prep (local)
mkdir -p projects/$NAME/input && cp ~/Downloads/photo.jpg projects/$NAME/input/
python3 scripts/prep_photos.py projects/$NAME/input -o projects/$NAME/photos_prepped
#   group photo: add --crop mum=family.jpg:0.05,0.1,0.45,1.0  (fractions of width/height)
#   notes (glasses / pet / who to render): projects/$NAME/photos_prepped/subjects.json

# Stage 2: pixarification in ChatGPT, two passes, both required
python3 scripts/chatgpt_prompts.py projects/$NAME/photos_prepped -o projects/$NAME/renders -s pixar -v 2
#   -> make the images in ChatGPT as the sheet says, download them, then:
python3 scripts/import_images.py projects/$NAME/renders --from ~/Downloads/chatgpt
python3 scripts/chatgpt_prompts.py projects/$NAME/renders -o projects/$NAME/renders_fixed -s proportion_fix
python3 scripts/import_images.py projects/$NAME/renders_fixed --from ~/Downloads/chatgpt2
python3 scripts/make_review_pdf.py projects/$NAME/photos_prepped projects/$NAME/renders_fixed \
  -o projects/$NAME/review.pdf --source-dir projects/$NAME/input --title "Figurine Review"

# ⛔ STOP. Send review.pdf. Wait for approval. Copy the chosen render to projects/$NAME/approved/.

# Stage 3: 3D generation on your Studio subscription - Claude through the Tripo Studio MCP,
#   or you by hand on tripo3d.ai:
#   Image to 3D with approved/me.png (latest model, texture on, PBR off), then export the SAME
#   model as GLB (with texture) and as 3MF (or STL), download both, then:
python3 scripts/import_tripo_web.py projects/$NAME/models --name me \
  --glb ~/Downloads/<model>.glb --geometry ~/Downloads/<model>.3mf
#   (gen_textured_for_color.py / image_to_3d.py are the old API-credit route - not for subscription credits)

# Stage 4: colour (free; iterate here)
python3 scripts/palette_check.py --image projects/$NAME/approved/me.png -n 5     # seed, then clean by eye
python3 scripts/colorize_3mf.py projects/$NAME/models/me_textured.glb \
  --geometry projects/$NAME/models/me_geometry.3mf -o projects/$NAME/models/me_colored.3mf \
  --palette "#1B3C9E,#B81E1E,#D9A128,#E8B98F,#14100E" --height 120 --obj \
  --black-chroma 8 --color-space lab --luma-weight 0.35

# Stage 5: verify (mandatory)
python3 scripts/render_3mf.py projects/$NAME/models/me_colored.3mf -o projects/$NAME/models/me_views.png
python3 scripts/verify_3mf.py projects/$NAME/models/me_colored.3mf --height 120

# Stage 6: split, only if colours > printer slots (Tripo MCP twice: segment, then quick_cap)
python3 scripts/colorgroup_to_painted.py projects/$NAME/models/me_colored.3mf -o projects/$NAME/models/me_painted.3mf
python3 scripts/split_painted_3mf.py projects/$NAME/models/me_painted.3mf -o projects/$NAME/models/split --slots 4  # pass 1
python3 scripts/split_painted_3mf.py projects/$NAME/models/me_painted.3mf -o projects/$NAME/models/split --slots 4 \
  --group HEAD=0 --group BODY=1,2,3 --sweep HEAD=1C --sweep BODY=4                                               # pass 2
python3 scripts/verify_3mf.py projects/$NAME/models/split/*.3mf --slots 4
```

Each script prints full usage with `-h`. Outputs are idempotent: an existing file is skipped, so
delete it to regenerate.

## The Tripo hand-off (exit code 3)

When a script needs Tripo, it does not call it. It:

1. prints the steps, e.g. `tripo_image_to_3d {"input": "/abs/approved/me.png", "model": "v3.5-20261108", "texture": true, "pbr": false}`,
   then `tripo_convert {"input": "{model.task_id}", "format": "3MF"}`, each with the folder to
   download into;
2. writes the same steps to `<...>_TRIPO_TODO.md` and `.json`, and exits **3**. Nothing has been
   spent at this point.

Claude then:

1. calls `tripo_plan` with those steps and shows you the cost;
2. waits for your "confirm";
3. runs each step: the tool, then `tripo_task_wait` until it succeeds, then
   `tripo_download(task_id, output_dir=<the folder given>)`;
4. re-runs the script.

The script finds the downloaded folders (`model.glb` / `model.3mf` + `task.json`) and carries on.
A step whose folder already has a `task.json` is never listed again, so re-running never spends
twice. `<stem>_tasks.json` records which task made which file.

| Script | Tripo MCP steps | Download folders |
|---|---|---|
| `gen_textured_for_color.py` | `tripo_image_to_3d` (texture, no PBR) → `tripo_convert` 3MF of the **same** task | `models/tripo/<n>_textured/`, `<n>_geometry/` |
| `image_to_3d.py` | `tripo_image_to_3d` (no texture) → `tripo_convert` 3MF | `models/tripo/<n>_model/`, `<n>_geometry/` |
| `segment_paint_3mf.py` | `tripo_segment` of a local GLB the script exports | `<out>/seg_cache/<n>_<hash>_seg_<granularity>/` |
| `split_painted_3mf.py` | `tripo_segment`, then (after the match-error check passes) `tripo_mesh_complete` `quick_cap` | `<out>/cache/...` |

## Scripts

| Script | Runs | What it does |
|---|---|---|
| `prep_photos.py` | local | EXIF-rotate, resize, crop people out of group photos (`--crop`) |
| `chatgpt_prompts.py` | writes a ChatGPT sheet | Styled renders, variants, proportion fix, touch-ups (`--edit`, `-s fix_spectacles`) |
| `import_images.py` | local | Files the images you bring back from ChatGPT under the sheet's names (PNG, alpha onto white) |
| `make_review_pdf.py` | local | Before/after PDF with variant columns, originals on the title page |
| `import_tripo_web.py` | local | **Stage 3 default**: imports the GLB + 3MF/STL you downloaded from tripo3d.ai, checks colour, watertightness and same-model; `--single --height` for one-colour prints |
| `image_to_3d.py` | Tripo MCP hand-off | Stage 3 on API credits, **single-colour**: render → 3MF scaled to `--height` |
| `gen_textured_for_color.py` | Tripo MCP hand-off | Stage 3 on API credits, **colour**: textured GLB (colour) + watertight 3MF (geometry) from one task |
| `palette_check.py` | local | k-means palette seed from a render, plus the Lab-L gap preflight |
| `colorize_3mf.py` | local | Fuses GLB and 3MF into an N-filament 3MF (per-vertex decision) |
| `segment_paint_3mf.py` | Tripo MCP hand-off | Block colouring: one flat colour per geometric part |
| `colorgroup_to_painted.py` | local | Bare colorgroup 3MF → Bambu project with `paint_color`. **Required before splitting** |
| `split_painted_3mf.py` | Tripo MCP hand-off | Splits a painted project into parts and carries the paint over |
| `render_3mf.py` | local | Renders a 3MF the way the slicer shows it: **the** colour check |
| `verify_3mf.py` | local | Structural check: zip order, `<build>` items, independent load, geometry, filaments |

Files starting with `_` are shared modules:

| Module | Contents |
|---|---|
| `_color.py` | Lab colour, snapping, k-means |
| `_mesh.py` | loading, orientation, topology |
| `_threemf.py` | 3MF/Bambu I/O, `paint_color` codec |
| `_render.py` | z-buffer renderer |
| `_tripo_mcp.py` | the Tripo MCP hand-off: steps, TODO files, reading `tripo_download` folders |
| `_segment.py` | segmentation helpers |
| `_util.py` | listing images |

## Testing without credits

```bash
bash tests/smoke_test.sh        # needs Node >= 22.12 (npx fetches tripo-cli)
```

The smoke test runs the whole pipeline offline:

- **Images.** Synthetic "ChatGPT downloads" go through prep, both prompt sheets, both imports and
  the review PDF.
- **Tripo.** A synthetic textured figure with baked shadows and a hairline fringe is served from a
  **fake Tripo v3 server** on localhost (`tests/fake_tripo_server.py`). Every Tripo step runs
  through the **real Tripo MCP server** (tripo-cli 0.11) pointed at that fake.
  `tests/run_tripo_todo.py` plays Claude: it runs each `_TRIPO_TODO.json` through the MCP the way
  Claude would, using the same tool names, arguments and `tripo_download` folders. It refuses to
  run against anything but localhost. The test uses a temporary `TRIPO_HOME`, so your real sign-in
  is untouched.
- **Stages 3–6, end to end:**
  - generate, colour plain and tuned, render, verify
  - convert to a Bambu project
  - split into separate files and into a single file
  - block-colour
  - the single-colour path
  - check that an empty-`<build>` file is rejected

It tests this code and the MCP hand-off against Tripo's documented interface. It does not test
Tripo's or ChatGPT's output.

## What has and has not been verified

**Verified here (offline):**

- every local tool on synthetic data
- the Tripo hand-off through the real tripo-cli 0.11.6 MCP server (fake backend): the step
  arguments are accepted, `tripo_download` folders are read, the same-task check passes,
  segmentation match error is 0.000 mm, and re-runs never re-list finished steps
- the ChatGPT hand-off: sheets, subject notes (glasses, pet, group-photo subject), import by name
  and by download order, `--as` overrides
- the `paint_color` codec: slots 1–18 round-trip, and `4`, `8`, `0C`, `1C`, `2C` are slots 1–5
- the gist's two headline defects reproduce on synthetic data, and both fixes work:
  - `--black-chroma 8` took black from 35.7% to 21.2%
  - `--open` took white regions from 20 to 1

**Not yet verified:**

- **Real Tripo and ChatGPT output.** No real Tripo task was run and no ChatGPT image was made while
  building this. The first real job should be watched.
  - Tripo does not document the up-axis of its GLB, so geometry orientation is auto-detected
    against the GLB and the result is printed.
  - The pipeline's measurements (EXP log) were made on Tripo v3.1. H3.5 is the default now: check
    the first colourised model against `render_3mf.py` before trusting the old knob values blindly.
  - H3.5 meshes can be much denser (up to 2M triangles). The local tools handle it, but expect
    slower colourising.
- **Bambu Studio.** No output has been opened in it. `verify_3mf.py` checks the structure Bambu
  needs, but the gist's rule stands: say plainly in a handoff when nobody has opened the file in a
  slicer.
- **Project settings without a template.** `colorgroup_to_painted.py` without `--template` writes a
  minimal `project_settings.config` (printer X1C, PLA). Pass `--template` with any project saved from
  Bambu Studio for your printer to get exact presets.

## Deviations from docs/WORKFLOW.md

1. **Images come from ChatGPT, not fal.ai.** The scripts write the prompts (the gist's prompts,
   unchanged except for a "tall portrait (2:3)" line) plus a file-naming sheet, and you make the
   images. This changes Stage 1:
   - There is no background removal. The prompts ask for a plain white background, and the "before"
     column uses the prepped photo.
   - Group photos are cropped with `--crop` or described in `subjects.json`, instead of Moondream
     detection.
   - Glasses are noted in `subjects.json` (Claude can look at the photos), instead of a Moondream
     query.
   - Quality tiers (`-q`) are ChatGPT's business.
2. **Stage 3 by hand on tripo3d.ai** (subscription credits), imported with `import_tripo_web.py`.
   The pairing of textured GLB and watertight geometry from one model is checked geometrically
   (mean distance < 1% of height) instead of by task id. Watertightness is checked, not repaired.
   This route has not yet been tried on a real tripo3d.ai export.
3. **Other Tripo steps go through the Tripo MCP, not the HTTP API.** Every Tripo step is a call
   Claude makes through the MCP after you confirm the cost (see "The Tripo hand-off").
   - Model `v3.5-20261108` (H3.5), not `v3.1-20260211`. `--model-version` goes back.
   - The order of spending is unchanged: segment, check the match error, *then* quick_cap.
   - Segmentation uploads the mesh as a Y-up GLB, since Tripo does not take 3MF input.
   - `tripo_download`'s `task.json` keeps `normalize_scale` but not `normalize_translation`, so the
     map back to millimetres is one global bounding-box affine. The match error is the gate.
4. **`requirements.txt` is complete**: it adds `networkx` and `lxml`, which trimesh's 3MF loader
   needs, and drops every API client.
5. **`colorize_3mf.py --preview`** uses the exact z-buffer renderer, so the EXP-020 speckle cannot
   happen. Sign-off is still `render_3mf.py`, because only that reads the shipped file.
6. **`--geometry-up-axis auto`** picks the axis rotation of the 3MF that best matches the GLB
   (format convention preferred) and prints the score. A mean transfer distance above 1% of height
   warns that the two files are not from the same task.
7. **Additions:**
   - `palette_check.py`
   - `chatgpt_prompts.py --edit`
   - `verify_3mf.py --height/--slots`
   - `split_painted_3mf.py --slots/--allow-match-error`
   - `colorgroup_to_painted.py --plate-center`
   - `gen_textured_for_color.py --texture-quality/--delight`. `--delight` is untested: compare
     before adopting it.
   - The `--remap NAME=FROM:TO` syntax, which the source left undefined.
8. **Pixar/funko prompts** also ask for a matte finish and even lighting, to reduce the baked
   specular and shadow behind the rim and black-bleed defects. This is unmeasured: compare on a
   real job.

## Layout

```
.mcp.json                 # registers the Tripo MCP server for Claude Code (repo root)
figurines/
├── scripts/              # the pipeline
├── docs/                 # WORKFLOW.md (spec), auto_coloring.md (experiment log)
├── .claude/skills/       # agent procedures: pixar-figurine-render, figurine-colorize,
│                         #   figurine-blockcolor, figurine-split
├── tests/                # synthetic figure, fake Tripo server, MCP test client, smoke test
└── projects/<slug>/      # one folder per client job (gitignored)
```

Anything worth keeping beyond one job goes into `docs/auto_coloring.md` or a skill, because
`projects/` is gitignored.
