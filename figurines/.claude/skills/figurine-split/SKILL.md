---
name: figurine-split
description: Stage 6 - split an already-coloured (often client hand-cleaned) Bambu project into semantic parts so no single part needs more filaments than the printer has slots, carrying the paint over face-by-face (split_painted_3mf.py; tripo_segment + tripo_mesh_complete quick_cap through the Tripo MCP, ~30-40 credits then cached). Use when a coloured figurine needs e.g. 5 filaments on a 4-slot printer. Not a colouring tool and not a palette reducer.
---

# Split a painted model to fit a slot budget

This is **not** a colouring tool. If the model isn't coloured yet, use `figurine-colorize`. If you
just want fewer colours, change the palette and re-run `colorize_3mf.py`.

## 0. Protect the client's file

Work on a copy. The splitter only reads its input and prints its md5 before and after, but **say so
in the handoff**. That file holds hand clean-up that cannot be regenerated.

## 1. Bare 3MF → real Bambu project (required)

Stage 4 output is bare: mesh and `<build>` share one file. Splitting that would produce parts that
open on a blank plate. The splitter hard-stops on bare input.

```bash
python3 scripts/colorgroup_to_painted.py <colored>.3mf -o <colored>_painted.3mf [--template <a Bambu project>]
```

A project the client saved from Bambu Studio is already in the right shape. `trimesh` raising
`KeyError: 'world'` on any output is the tell for an empty build. It is never a quirk.

## 2. Pass 1: segment, close, inspect (paid once, then cached)

```bash
python3 scripts/split_painted_3mf.py projects/$NAME/models/<painted>.3mf -o projects/$NAME/models/split --slots 4
```

Pass 1 takes three runs of that same command, with two Tripo MCP hand-offs (see
`figurine-colorize`, "Tripo hand-off"):

1. **exit 3**: `tripo_segment` on a GLB it exported. Plan, user confirms, run, download, re-run.
2. **exit 3**: it has checked the match error. Only then does it ask for `tripo_mesh_complete`
   with `completion_mode` `quick_cap` on the segment task. Run, download, re-run.
3. **Parts table.**

Tell the user up front that there are two small billed steps, and plan both together if you like.
But **do not run quick_cap if run 2 stopped on a match error**.

- **Health check: `match error` must read 0.000 mm mean and max.** Anything else means the
  alignment is wrong. Stop. Do not accept a fuzzy transfer.
- Read the parts table (faces, z-range, inventory) and open `split/<name>_parts.png`. Parts are
  largest-first, but **identify the head; don't assume `part_0`**. One model had the body at index 0.
- Closing uses `quick_cap`. Never `ai_completion` (EXP-018). Never PyMeshFix on small parts: it
  deleted 8,371 faces from a torso.

## 3. Choose groups so EVERY group fits the budget

- The natural line is **head/hair vs everything else**. Split semantically, never with a horizontal
  cut plane: hair hanging to the waist defeats every plane.
- A split only pays off if a part drops below the slot count. Build the groups and measure before
  declaring it necessary or useless. If no grouping fits, say so: the honest answer is a palette
  change (merge two near-identical filaments, re-colorize).

## 4. Pass 2: write (free: the Tripo downloads are cached in `split/cache/`)

```bash
python3 scripts/split_painted_3mf.py projects/$NAME/models/<painted>.3mf -o projects/$NAME/models/split \
  --slots 4 --group HEAD=0 --group BODY=1,2,3 --sweep HEAD=1C --sweep BODY=4
```

- **`--sweep` is effectively mandatory.** Segmentation boundaries drag neighbour colour across
  (5,810 hair faces once landed on a body). Unswept, the part still needs that filament for 1% of
  its faces.
- Codes are **slot indices**: `4`, `8`, `0C`, `1C`, `2C` are slots 1..5. The real colours come
  from `Metadata/project_settings.config` (printed at the top). **Never rank-match** against your
  colorize palette: the client may have repainted.
- Keep codes and palette as they are. Don't "compact" a part to slots 1–4, because that risks
  silent swaps. Unused slots cost nothing.
- `--single-file` puts all groups in one 3MF, side by side, each on z=0. Separate files (the
  default) keep the source frame, so loading all of them reassembles the model. Use separate files
  when parts print on different days with different spools.
- Optional: `--drop-detached MM` removes tiny loose shells. `--remap NAME=FROM:TO` recodes a group.

## 5. Verify and hand off

The splitter runs `verify_3mf.py` on every output. Also render each one with `render_3mf.py`.
Report per part:

- faces, bodies, filament inventory with hex
- cap faces invented (they are interior)
- stray faces swept, and from which colour
- source md5 unchanged
- any part with `bodies > 1`: merged members abut on their cut and slice as one mass, but Bambu
  lists them separately. That is expected; say so.
- whether anyone opened the parts in a slicer
