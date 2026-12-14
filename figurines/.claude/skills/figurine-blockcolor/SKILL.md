---
name: figurine-blockcolor
description: Stage 4 alternative - colour a figurine with one flat colour per Tripo geometric part (segment_paint_3mf.py; one tripo_segment through the Tripo MCP, ~40 credits, then cached). Use only when flat, clean, seam-aligned colour blocks are wanted for their own sake, or when per-vertex colouring cannot give clean boundaries. Not the fix for shadows going black (that is colorize_3mf.py --black-chroma 8, free).
---

# Block colouring (one flat colour per part)

Input: the Stage 4.2 pair (`<n>_textured.glb` and `<n>_geometry.3mf`) from the `figurine-colorize`
skill.

## First, check whether you need this

If the complaint is "the shadows went black", **do not pay for segmentation**. Run
`colorize_3mf.py --black-chroma 8`: it measured 5.4% black / 10.4% white, against 5.3% / 10.1% for
the 40-credit hybrid (EXP-022).

## Run (hybrid, usually what you want)

```bash
python3 scripts/segment_paint_3mf.py projects/$NAME/models/<n>_textured.glb \
  --geometry projects/$NAME/models/<n>_geometry.3mf \
  -o projects/$NAME/models/seg/<n>_blockcolor.3mf \
  --palette "#2C8B85,#DDA070,#1A1A1A,#F0EFEA" --height 150 \
  --granularity detailed --mixed-frac 0.95 --black-chroma 8 \
  --color-space lab --luma-weight 0.35 --obj
```

- Hybrid (`--mixed-frac 0.95`) flattens parts that are at least 95% one colour. Elsewhere it uses
  the per-vertex snap with black chroma-gated, which keeps hair and brows.
- `--mixed-frac 0` is strict block: every part flat, nothing per-vertex.
- **Always pass `--color-space lab --luma-weight 0.35`.** This tool's default is RGB, where grey hair
  is nearer teal than white.
- `--granularity detailed`. The MCP's `tripo_segment` takes `segmentation_granularity`; an older
  note saying it can't is obsolete.
- The first run exports the mesh as a GLB and **exits 3** with one Tripo MCP step:
  `tripo_segment` on that local file, `segmentation_granularity` as given, downloaded into
  `models/seg/seg_cache/...`. Run it as in `figurine-colorize`, "Tripo hand-off": plan, user
  confirms, tool, wait, download. Then re-run the same command.
- It costs about 40 credits. The download is kept in `seg_cache/`, so re-running with another
  palette is free.
- **Never call `tripo_mesh_complete` / quick_cap here.** The segmentation is only a face label map on the
  untouched mesh.

## Check the run before trusting it

- `match error` must read **0.000 mm**.
- `unclaimed -> nearest neighbour` should be **well under 0.1%**.
- `100.00% unclaimed` and `0.0% of faces differ` mean the part→mm map degenerated. The output is
  then silently identical to the per-vertex result. Stop and fix it.
- Then run Stage 5 exactly as in `figurine-colorize`: `render_3mf.py` plus `verify_3mf.py`.

## Hand-painting from a parts map

```bash
  --parts-map projects/$NAME/models/seg/<n>_parts_map.3mf     # one distinct colour per part + table
python3 scripts/render_3mf.py projects/$NAME/models/seg/<n>_parts_map.3mf
  --part 10=#F0EFEA --part 6=#1A1A1A                         # overrides run last, beat everything
```

A `--part` colour that is not in the palette is **appended as a new slot**, so watch the filament
count.

## The limit you must state up front

Strict block drops **every feature with no geometry of its own**. Examples are hair fused into the
cranium, brows, a moustache, logos and flag text. On one model the whole head came back as a single
part and the hair went skin-coloured. No `--part` override can rescue it, because the hair is not a
part. Use hybrid, and **say what was lost in the handoff** rather than shipping a bald figurine.
