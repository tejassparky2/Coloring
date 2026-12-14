# Coloring

Custom figurine pipeline: client photo → stylised render → 3D model → multi-filament coloured 3MF
for Bambu Studio.

Everything lives in **[`figurines/`](figurines/)**. Start with
[`figurines/README.md`](figurines/README.md). The full specification is in
[`figurines/docs/WORKFLOW.md`](figurines/docs/WORKFLOW.md).

```bash
cd figurines
pip install -r scripts/requirements.txt
bash tests/smoke_test.sh        # offline end-to-end check, no API keys needed
```
