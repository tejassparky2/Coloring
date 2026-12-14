---
name: figurine-colorize
description: Stages 3-5 of the figurine pipeline - generate the 3D model from an APPROVED render with Tripo, colour it into an N-filament 3MF per vertex (colorize_3mf.py), and verify it. The default colour path. Use when a render has been approved and a coloured or single-colour print is needed, when tuning palette / shadows-going-black / light rims / grey hair, or when verifying a colour 3MF before handoff.
---

# Approved render → coloured, verified 3MF

Prerequisite: a human approved a specific render in `projects/$NAME/approved/`. If not, **stop**.
Load the keys first: `cd figurines && set -a; source .env; set +a`.

## Stage 3: Tripo (spends credits; run once per image)

Choose the path **before** spending credits. They are different Tripo calls.

| Want | Command |
|---|---|
| single-colour print | `python3 scripts/image_to_3d.py projects/$NAME/approved -o projects/$NAME/models --height 120` |
| N-filament colour | `python3 scripts/gen_textured_for_color.py projects/$NAME/approved/<n>.png projects/$NAME/models` |

- The default height is 120 mm. For couples: man 120, woman 110. Run each person separately.
- The colour path writes two files from **one** model task: `<n>_textured.glb` (the colour source,
  not printable) and `<n>_geometry.3mf` (watertight). Same task means same frame, which Stage 4
  relies on.
- Task ids go to `models/<n>_tasks.json` **before** polling. A killed run costs nothing: re-run the
  same command and it resumes. **Never delete a `_tasks.json`** unless you mean to pay again.
- Run a batch's Tripo jobs in parallel in the background.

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
