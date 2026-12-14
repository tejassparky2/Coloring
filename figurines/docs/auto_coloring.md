# Auto-colouring experiment log

This log records *why* the colouring pipeline works the way it does. Each entry records a measured
result, positive or negative. A clever idea that was tried, measured and rejected goes here too,
so nobody spends another afternoon on it.

`projects/` is gitignored. Anything learned on a client job that should outlive the job goes here
or into a skill file under `.claude/skills/`, never only into a project folder.

**Entry format:** `EXP-NNN — title`, then the date, the model/job, what was tried, the numbers, and
the verdict.

---

## Carried over from the source specification

The entries below are summaries of findings cited in `docs/WORKFLOW.md`. Their raw data was not part
of the source and is not in this repository.

### EXP-018 — `ai_completion` for closing segmented parts: rejected
Tripo `/mesh/complete` with `ai_completion` resamples the entire surface and still does not close
the parts. Use `completion_mode: quick_cap` (WORKFLOW 7.5).

### EXP-020 — `colorize_3mf.py --preview` speckle is an artefact
The original point-splat preview let occluded back geometry punch through front faces. That faked
salt-and-pepper speckle that was not in the model. The tell was a front view speckled and a side
view clean in the same PNG. Several tuning runs were wasted on it. Sign off with `render_3mf.py`
only. In this implementation `--preview` uses an exact z-buffer, but it still renders in-memory
arrays, not the shipped file.

### EXP-021 — paint transfer through Tripo segmentation is lossless
Bambu `paint_color` is a per-triangle attribute on the unmodified mesh (attribute count equals face
count). `mesh_segmentation` is a partition, not a resample: face count −0.03%, vertex count rises,
and 99.90% of part vertices are within 1e-6 of an original. A centroid KDTree therefore transfers
paint at 0.000 mm, and about 97% of faces inherit verbatim.

### EXP-022 — shadows going black: `--black-chroma`, not `--luma-weight`, not segmentation
Baked AO is multiplicative, so it drives L **and** chroma to zero. On one model 14.6% of faces went
black, and 62% of those were shaded teal and skin.

| Run | Black faces | White faces |
|---|---|---|
| `--black-chroma 8` | 5.4% | 10.4% |
| `--luma-weight 0.35` | 14.7% (from 14.5%; slightly worse) | — |
| 40-credit block-colour hybrid | 5.3% | 10.1% |

Verdict: try the free knob first.

### EXP-023 — light rim on hairlines: morphological opening, not a majority filter
The rim is spatial, not chromatic: the fringe texels really are light. `--open "#lightest=6"` took
white components from 518 to 31 and tiny ones from 424 to 0, with eyes and teeth intact. A majority
filter on a 10-face band left white at 312,165 faces (from 312,312) and made components worse
(842 → 1777).

### Palette preflight (5.1)
A Lab-L gap of more than about 30 between black and the next-lowest palette colour predicts shadow
bleed into black. One failing model had a 43-point empty band (9.3 → 52.6) and 14.6% of faces in
black. No palette with a gap under 24 has bled.

---

## Entries from this implementation

### EXP-024 — offline reproduction on a synthetic figure (2026-12-14)
`tests/make_synthetic_figure.py` builds a deformed icosphere (81,920 faces). Its texture is
black/skin/teal/gold/white, with multiplicative AO baked into the chin, waist and skirt folds, and
a 1–2 texel light fringe on the hairline. The palette `#2C8B85,#E2B088,#16120F,#F0ECE2,#D8A028` has
a 46.9 L gap above black, so the preflight warns.

| Run | Black faces | White components |
|---|---|---|
| plain `colorize_3mf.py` | 35.7% (creases and folds snapped to black) | 20 |
| `--black-chroma 8 --open "#F0ECE2=2"` | 21.2% (hair only) | 1 (16 tiny → 0) |

Verdict: both mechanisms reproduce, and both fixes behave as documented. This is synthetic data. It
confirms the code paths, not the numbers on a real Tripo model.
