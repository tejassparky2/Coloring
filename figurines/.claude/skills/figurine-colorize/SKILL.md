---
name: figurine-colorize
description: Stages 3-5 of the figurine pipeline - get the 3D model of an APPROVED render from Tripo (by default the user generates it on the tripo3d.ai website and you import the downloads with import_tripo_web.py; alternatively through the Tripo MCP on API credits), colour it into an N-filament 3MF per vertex (colorize_3mf.py), and verify it. The default colour path. Use when a render has been approved and a coloured or single-colour print is needed, when tuning palette / shadows-going-black / light rims / grey hair, when verifying a colour 3MF before handoff, or when a figurine script exits 3 asking for Tripo MCP steps.
---

# Approved render → coloured, verified 3MF

Prerequisite: a human approved a specific render in `projects/$NAME/approved/`. If not, **stop**.
Work from `figurines/`. No API keys: Tripo runs through the **Tripo MCP** (server `tripo` in the
repo's `.mcp.json`, tools `tripo_*`), billed to the signed-in Tripo account.

## Tripo hand-off (exit 3): how every Tripo step runs

No script calls Tripo. A script that needs Tripo:

- prints `NEEDS TRIPO (exit 3)` with numbered steps;
- writes them to `<...>_TRIPO_TODO.md` and `.json`;
- exits **3**. Nothing has been spent yet.

Then:

1. **MCP available?** If the `tripo_*` tools are not in this session:
   - say so;
   - point the user to the README "Setup": `npx -y tripo-cli@0.11 login --region ov`, start Claude
     Code from the repo root, approve the `tripo` server.

   In a cloud session you can run `npx -y tripo-cli@0.11 login --region ov` yourself in the
   background and pass the user the verification URL and code. Never ask for an API key in chat.
2. **Plan and confirm.** Call `tripo_plan` with every step from the TODO. Show the user the cost.
   **Wait for their explicit confirm.** The MCP requires this too. `tripo_balance` is free.
3. **Run each step in order.**
   - Call the tool with the step's `args` **exactly as printed**. Never drop `"model":
     "v3.5-20261108"`: the MCP default P2 costs about 3× more. Never drop `"pbr": false`.
   - `{<id>.task_id}` means the task_id that earlier step returned.
   - Call `tripo_task_wait` repeatedly until the status is `success`. On `failed` or `banned`, stop
     and report; do not silently re-roll.
   - Call `tripo_download` with `{"task_id": ..., "output_dir": <download_to exactly>}`.
   - Skip a step whose `download_to/task.json` already exists.
4. **Re-run the same command.** The script prints it as "then re-run". It finds the downloads and
   carries on, possibly asking for the next step: Stage 6 asks for quick_cap only after the match
   error has passed.
5. **Report the cost.** At the end, call `tripo_usage` with the task_ids and report the credits.

Insufficient credits: stop. Give the user the top-up link and do nothing billed until they confirm.
**Never delete a `tripo/` download folder or a `_tasks.json`** unless you mean to pay again.

## Stage 3 (default): Tripo Studio subscription credits, then import

There are two ways to make the files, and both end in `import_tripo_web.py`.

**A. The Tripo Studio MCP**, if its tools are in this session. This is the official server at
`https://msapi.tripo3d.ai/mcp`; its tools are named like `tripo_*_model`, `tripo_export_model` and
`tripo_get_model_export`.

1. **Read the connected tool schemas first.** Never assume argument names or export formats.
2. Show the user the planned operations and their cost. Image-to-3D v3.5 is about 30 credits plus
   texture. Wait for their confirm.
3. Generate with the latest HD model, texture on and PBR off, from the approved render. Upload it
   with `tripo_create_image_upload_grant` (see the Studio skill's delivery notes).
4. Export **that same model** as GLB, and as 3MF if offered, else STL. Download from
   `tripo_get_model_export`'s signed URL into `projects/$NAME/models/web/`.
5. Run the import below.

If the Studio MCP is not connected, tell the user how to connect it: in a cloud session or the
Claude app, add a custom connector at claude.ai/customize/connectors with that URL, sign in, then
start a new session. On their computer, `/mcp` → `tripo-studio`.

**The `tripo_*` tools from `tripo-cli` (developers.tripo3d.ai) bill API credits, not the
subscription.** Do not use them for Stage 3 unless the user asks for the API route.

**B. By hand on tripo3d.ai.** You cannot drive the website from a cloud session: it sits behind
Cloudflare's bot check, and you must not sign in as the user. Tell them:

1. On tripo3d.ai, use **Image to 3D** with the approved render
   (`projects/$NAME/approved/<n>.png`). Pick the latest model (3.5) if offered. Texture **on**; PBR
   **off** if there is a switch.
2. Export **the same generated model** twice and download both:
   - **GLB with texture**: the colour source;
   - **3MF (or STL)**: the geometry.

   Single-colour print: the 3MF/STL alone is enough.
3. Upload or give you the two files.

Then:

```bash
python3 scripts/import_tripo_web.py projects/$NAME/models --name <n> --glb <file>.glb --geometry <file>.3mf
python3 scripts/import_tripo_web.py projects/$NAME/models --name <n> --geometry <file>.stl --single --height 120  # one colour
```

It writes `<n>_textured.glb` and `<n>_geometry.3mf`, which is exactly what Stage 4 reads. It
**FAILS** and writes nothing when:

- the GLB has no texture;
- the geometry is not watertight (`--allow-open` to override): ask for the 3D-print export, or use
  the API route below, whose `tripo_convert` repairs;
- the two files do not line up (mean > 1% of height; `--allow-mismatch`): they were exported from
  different generations.

STL triangles are welded. Orientation and units are worked out against the GLB.

This website route is **not yet tested on a real tripo3d.ai export**. On the first job, report:

- the watertight result;
- the same-model distance;
- the `render_3mf.py` image.

The import is local and free; the website generation is the user's.

## Stage 3 (alternative, API credits): through tripo-cli

Use this only if the user explicitly asks for it: it spends developer-account API credits, not their
subscription. It needs the `tripo-cli` MCP, which is no longer in `.mcp.json`. Choose the path **before** spending credits. They are different Tripo calls.

| Want | Command |
|---|---|
| single-colour print | `python3 scripts/image_to_3d.py projects/$NAME/approved -o projects/$NAME/models --height 120` |
| N-filament colour | `python3 scripts/gen_textured_for_color.py projects/$NAME/approved/<n>.png projects/$NAME/models` |

- Both exit 3 on the first run (hand-off above). Run them again after the MCP steps.
- The default height is 120 mm. For couples: man 120, woman 110. Run each person separately.
- The colour path is two steps from **one** model task:
  - `tripo_image_to_3d` (texture on, PBR off, H3.5) → `<n>_textured.glb`: the colour source, not
    printable;
  - `tripo_convert` 3MF **of that same task_id** → `<n>_geometry.3mf`: watertight.

  Same task means same frame, which Stage 4 relies on. The re-run checks this ("same model task:
  confirmed") and refuses a 3MF converted from another task.
- Model: H3.5 (`v3.5-20261108`) by default. `--model-version v3.1-20260211` is the model the
  experiment log was measured on. H3.5 meshes can be denser, so colourising is slower.
- Several images: collect the TODOs, plan them all in one `tripo_plan`, confirm once, then run.

## Stage 4: colour (free; iterate here as often as you like)

1. **Palette**: N filament hexes, where N is the slot budget.
   `python3 scripts/palette_check.py --image projects/$NAME/approved/<n>.png -n 5`
   seeds one with k-means. Then **clean it up by eye** into saturated, filament-like colours.
   Spend slots on regions: a 5-colour human is typically skin / hair-and-dark / two garments / gold.
   If something has no slot (white text on a flag), say so in the handoff.
   Preflight: `palette_check.py --palette "..."`. A gap of more than 30 L above black predicts
   shadow bleed.
2. **Run it:**
   ```bash
   python3 scripts/colorize_3mf.py projects/$NAME/models/<n>_textured.glb \
     --geometry projects/$NAME/models/<n>_geometry.3mf -o projects/$NAME/models/<n>_colored.3mf \
     --palette "#1B3C9E,#B81E1E,#D9A128,#E8B98F,#14100E" --height 120 --obj
   ```
   Always pass `--obj`. Keep `--encoding colorgroup` (the default): `basematerials` shows **no**
   colour in Bambu. The transfer distance it prints should be about 0.000 mm. If it isn't, the two
   files are not from the same task.
3. **Tune only on evidence** from the Stage 5 render or the printed face percentages:

| Symptom | Add |
|---|---|
| dark creases (chin, armpits, folds) go black: **the most common human defect** | `--black-chroma 8` |
| light rim along every hairline/brow/eye | `--open "#<lightest>=6"` |
| grey hair snaps to a garment colour; shaded white bleeds into gold | `--color-space lab --luma-weight 0.35` |
| white body + black mane speckle | `--dark-below <L> --color-space lab` (**always** with lab) |
| feet/base wrong colour | `--floor-color <hex> --floor-frac 0.05` |

Do not use `--luma-weight` for shadows-going-black: it makes it slightly worse. The rim is spatial,
so no colour knob touches it. Never use a majority filter. `--open` removes what is thin
(< 2×radius faces), not what is small, so eyes survive.

## Stage 5: verify (never skip)

```bash
python3 scripts/render_3mf.py projects/$NAME/models/<n>_colored.3mf -o projects/$NAME/models/<n>_views.png
python3 scripts/verify_3mf.py projects/$NAME/models/<n>_colored.3mf --height 120 --slots <N>
```

- **Look at `_views.png`** and compare it with the approved render. It reads the shipped file the
  way the slicer does. `--preview` renders in-memory arrays, so never sign off on it.
- Read the face percentages. A necklace at 12% means bleed.
- `verify_3mf.py` is the structural check: `<build>` items and an independent `trimesh.load()`.
  **Never substitute your own parser.** `KeyError: 'world'` means the file opens blank.
- Do not chase sub-nozzle mesh slivers. Every real defect so far has been in the colour pass.

## Handoff

Report per model:

- path
- height and W×D×H
- filament count **with the hex list**
- watertight / open edges / bodies
- face %
- the `_views.png`
- **every deviation from the approved art**: a colour with no slot, or any surface Tripo invented
  (it fabricates backs it cannot see)
- which checks you actually ran, and say so plainly if nobody opened it in a slicer

Write `projects/$NAME/README.md` with the palette and the exact commands used. It is the only record.

Need flat geometric blocks? Use the `figurine-blockcolor` skill, but try `--black-chroma 8` first;
it is free and nearly identical. More colours than printer slots? Use the `figurine-split` skill.
