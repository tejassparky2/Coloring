# Coloring

Custom figurine pipeline: client photo → stylised render → 3D model → multi-filament coloured 3MF
for Bambu Studio.

Everything lives in **[`figurines/`](figurines/)**. Start with
[`figurines/README.md`](figurines/README.md). The full specification is in
[`figurines/docs/WORKFLOW.md`](figurines/docs/WORKFLOW.md).

- **Renders** are made by you in ChatGPT from prompt sheets the scripts write.
- **3D models**: you generate them on the Tripo website (your subscription credits) and
  `import_tripo_web.py` checks and files the downloads.
- **Tripo segmentation** (block colour, splitting) and the optional API-credit route go through the
  **Tripo MCP** (registered in [`.mcp.json`](.mcp.json)), after you confirm each plan.

```bash
cd figurines
pip install -r scripts/requirements.txt
npx -y tripo-cli@0.11 login --region ov   # only for the Tripo MCP steps (API credits)
bash tests/smoke_test.sh                  # offline end-to-end check: no keys, no credits
```
