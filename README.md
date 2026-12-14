# Coloring

Custom figurine pipeline: client photo → stylised render → 3D model → multi-filament coloured 3MF
for Bambu Studio.

Everything lives in **[`figurines/`](figurines/)**. Start with
[`figurines/README.md`](figurines/README.md). The full specification is in
[`figurines/docs/WORKFLOW.md`](figurines/docs/WORKFLOW.md).

- **Renders** are made by you in ChatGPT from prompt sheets the scripts write.
- **3D models** come from your **Tripo Studio subscription**. Claude uses the official Tripo
  Studio MCP (`https://msapi.tripo3d.ai/mcp`, registered in [`.mcp.json`](.mcp.json)), or you
  generate on tripo3d.ai by hand. Either way, `import_tripo_web.py` checks and files the downloads.

```bash
cd figurines
pip install -r scripts/requirements.txt
bash tests/smoke_test.sh                  # offline end-to-end check: no keys, no credits
```
