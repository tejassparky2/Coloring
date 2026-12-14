#!/usr/bin/env bash
# Offline smoke test of the whole pipeline - no keys, no credits, no ChatGPT.
#
#   bash tests/smoke_test.sh            (run from figurines/; needs Node >= 22.12)
#
# Tripo: every Tripo step goes through the REAL Tripo MCP server (tripo-cli,
# fetched by npx, or $TRIPO_MCP_CMD) pointed at tests/fake_tripo_server.py on
# localhost.  tests/run_tripo_todo.py plays Claude's part: it executes the
# <...>_TRIPO_TODO.json each script writes when it exits 3.  So the tool names
# and argument shapes the scripts print are checked against the real MCP
# schemas, and the files tripo_download writes are what the scripts read.
# TRIPO_HOME is a temp dir: your real Tripo sign-in is never touched.
#
# ChatGPT: synthetic images stand in for the ones you would download.
#
# Runs: prep_photos -> chatgpt_prompts -> import_images (2 passes) -> review PDF;
# import_tripo_web (website downloads: STL welded, same-model check, wrong model rejected);
# gen_textured_for_color (exit 3 -> MCP -> import) -> colorize (plain + tuned)
# -> render -> verify -> colorgroup_to_painted -> split (segment, then
# quick_cap, then parts) + pass 2 (separate files and --single-file) ->
# segment_paint -> image_to_3d; plus the empty-<build> negative test.
#
# It tests the scripts' plumbing and geometry code against Tripo's documented
# interface. It does NOT test Tripo's or ChatGPT's output quality.
set -euo pipefail
cd "$(dirname "$0")/.."
W=$(mktemp -d "${TMPDIR:-/tmp}/figurines-smoke.XXXXXX")
PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
echo "workdir $W  fake tripo :$PORT"

python3 tests/make_synthetic_figure.py "$W/fixtures"
python3 tests/fake_tripo_server.py --port "$PORT" --fixtures "$W/fixtures" --workdir "$W/fake_store" >"$W/server.log" 2>&1 &
SRV=$!
trap 'kill $SRV 2>/dev/null || true' EXIT
for _ in $(seq 50); do (echo >/dev/tcp/127.0.0.1/$PORT) 2>/dev/null && break; sleep 0.1; done
export TRIPO_API_BASE_URL="http://127.0.0.1:$PORT" TRIPO_API_KEY=fake TRIPO_HOME="$W/tripo_home"
export TRIPO_MCP_CMD="${TRIPO_MCP_CMD:-npx -y tripo-cli@0.11 mcp --toolset full}"

# run a script that must stop with exit 3 (needs Tripo), then run its TODO through the MCP
needs_tripo() {  # needs_tripo <todo.json> <command...>
  local todo=$1; shift
  set +e; "$@" >"$W/last.log" 2>&1; local rc=$?; set -e
  if [ $rc -ne 3 ]; then cat "$W/last.log"; echo "expected exit 3 (needs Tripo), got $rc"; exit 1; fi
  grep -q "NEEDS TRIPO" "$W/last.log"
  python3 tests/run_tripo_todo.py "$todo"
}

# run a command, then check its output contains a pattern (no early-closed pipes)
out_has() {  # out_has <pattern> <command...>
  local pat=$1; shift
  "$@" >"$W/out.log" 2>&1 || { cat "$W/out.log"; echo "command failed: $*"; exit 1; }
  grep -q -- "$pat" "$W/out.log" || { cat "$W/out.log"; echo "missing '$pat' in output of: $*"; exit 1; }
}

M="$W/models"; P="$W/project"
PAL="#2C8B85,#E2B088,#16120F,#F0ECE2,#D8A028"

echo "== Stages 1-2 (ChatGPT hand-off, synthetic images)"
mkdir -p "$P/input" "$W/downloads"
python3 - "$P/input" "$W/downloads" <<'EOF'
import os, sys, time
from PIL import Image
inp, dl = sys.argv[1:]
Image.new("RGB", (2400, 1600), (190, 150, 120)).save(f"{inp}/family.jpg")
Image.new("RGB", (900, 1200), (90, 120, 200)).save(f"{inp}/me.jpg")
for i in range(6):  # "downloads" in sheet order, ChatGPT-style names
    f = f"{dl}/ChatGPT Image {i}.png"
    Image.new("RGBA", (1024, 1536), (30 * i, 120, 160, 255)).save(f)
    os.utime(f, (time.time() - 60 + i,) * 2)
EOF
python3 scripts/prep_photos.py "$P/input" -o "$P/photos_prepped" --crop mum=family.jpg:0.05,0.1,0.45,1
echo '{"me": {"glasses": true}}' > "$P/photos_prepped/subjects.json"
python3 scripts/chatgpt_prompts.py "$P/photos_prepped" -o "$P/renders" -s pixar -v 2 > "$W/sheet.log"
grep -q "solid black" "$W/sheet.log"
out_has "4/4 filled" python3 scripts/import_images.py "$P/renders" --from "$W/downloads"
cat "$W/out.log"
out_has "solid black" python3 scripts/chatgpt_prompts.py "$P/renders" -o "$P/renders_fixed" -s proportion_fix
out_has "4/4 filled" python3 scripts/import_images.py "$P/renders_fixed" "$P"/renders/*.png
out_has "nothing to do" python3 scripts/chatgpt_prompts.py "$P/renders" -o "$P/renders_fixed" -s proportion_fix
python3 scripts/make_review_pdf.py "$P/photos_prepped" "$P/renders_fixed" -o "$P/review.pdf" --source-dir "$P/input"

echo "== Stage 3 (Tripo MCP -> fake Tripo)"
mkdir -p "$W/approved"
cp "$P/renders_fixed/me_v1.png" "$W/approved/me.png"
needs_tripo "$M/me_TRIPO_TODO.json" python3 scripts/gen_textured_for_color.py "$W/approved/me.png" "$M"
grep -q '"model": "v3.5-20261108"' "$W/last.log"
python3 scripts/gen_textured_for_color.py "$W/approved/me.png" "$M"
out_has "up to date" python3 scripts/gen_textured_for_color.py "$W/approved/me.png" "$M"   # idempotent
test ! -e "$M/me_TRIPO_TODO.json"

echo "== Stage 3 by hand (Tripo website downloads -> import_tripo_web.py)"
mkdir -p "$W/web"
python3 - "$W/fixtures" "$W/web" <<'PYEOF'
import sys, numpy as np, trimesh
fx, web = sys.argv[1:]
# a website-style STL of the same model: unwelded triangles, metres, Y-up
m = trimesh.load(f"{fx}/synth_geometry.3mf", force="mesh", process=False)
V = (np.asarray(m.vertices) / 1000.0) @ np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]]).T
tri = V[np.asarray(m.faces)].reshape(-1, 3)
trimesh.Trimesh(tri, np.arange(len(tri)).reshape(-1, 3), process=False).export(f"{web}/download.stl")
trimesh.creation.icosphere(4).export(f"{web}/other_model.stl")
PYEOF
python3 scripts/import_tripo_web.py "$W/web" --name me --glb "$W/fixtures/synth_textured.glb" \
  --geometry "$W/web/download.stl" --single --height 120
python3 scripts/verify_3mf.py "$W/web/me.3mf" --height 120
out_has "transfer distance: mean 0.00" python3 scripts/colorize_3mf.py "$W/web/me_textured.glb" \
  --geometry "$W/web/me_geometry.3mf" -o "$W/web/me_colored.3mf" --palette "$PAL" --height 150
if python3 scripts/import_tripo_web.py "$W/web_bad" --name me --glb "$W/fixtures/synth_textured.glb" \
     --geometry "$W/web/other_model.stl" >/dev/null; then echo "import accepted a different model!"; exit 1; fi
echo "mismatched website files rejected"

echo "== Stage 4"
python3 scripts/palette_check.py --palette "$PAL"
python3 scripts/colorize_3mf.py "$M/me_textured.glb" --geometry "$M/me_geometry.3mf" \
  -o "$M/me_plain.3mf" --palette "$PAL" --height 150 | tee "$W/plain.log"
python3 scripts/colorize_3mf.py "$M/me_textured.glb" --geometry "$M/me_geometry.3mf" \
  -o "$M/me_colored.3mf" --palette "$PAL" --height 150 --obj \
  --black-chroma 8 --open "#F0ECE2=2" | tee "$W/tuned.log"
black_plain=$(grep "#16120F:" "$W/plain.log" | tail -1 | awk '{print $(NF)}' | tr -d '%')
black_tuned=$(grep "#16120F:" "$W/tuned.log" | tail -1 | awk '{print $(NF)}' | tr -d '%')
python3 -c "import sys; p,t=$black_plain,$black_tuned; print(f'black faces: plain {p}% -> --black-chroma 8 {t}%'); sys.exit(0 if t < p - 5 else 1)"

echo "== Stage 5"
python3 scripts/render_3mf.py "$M/me_colored.3mf" -o "$M/me_views.png"
python3 scripts/verify_3mf.py "$M/me_colored.3mf" --height 150 --slots 5

echo "== negative: empty <build> must FAIL"
python3 - "$M/me_colored.3mf" "$W/blank.3mf" <<'EOF'
import re, sys, zipfile
src = zipfile.ZipFile(sys.argv[1])
with zipfile.ZipFile(sys.argv[2], "w") as z:
    for i in src.infolist():
        d = src.read(i.filename)
        if i.filename == "3D/3dmodel.model":
            d = re.sub(rb"<build>.*?</build>", b"<build/>", d, flags=re.S)
        z.writestr(i.filename, d)
EOF
if python3 scripts/verify_3mf.py "$W/blank.3mf" >/dev/null; then echo "verify accepted a blank build!"; exit 1; fi
if python3 scripts/render_3mf.py "$W/blank.3mf" -o "$W/blank.png" >/dev/null; then echo "render accepted a blank build!"; exit 1; fi
echo "blank build rejected by both"

echo "== Stage 6 (Tripo MCP -> fake Tripo)"
if python3 scripts/split_painted_3mf.py "$M/me_colored.3mf" -o "$M/split" 2>/dev/null; then
  echo "splitter accepted a bare 3MF!"; exit 1; fi
python3 scripts/colorgroup_to_painted.py "$M/me_colored.3mf" -o "$M/me_painted.3mf"
python3 scripts/verify_3mf.py "$M/me_painted.3mf"
SPLIT=(python3 scripts/split_painted_3mf.py "$M/me_painted.3mf" -o "$M/split" --slots 4)
needs_tripo "$M/split/cache/me_painted_TRIPO_TODO.json" "${SPLIT[@]}"   # tripo_segment
grep -q tripo_segment "$W/last.log"
needs_tripo "$M/split/cache/me_painted_TRIPO_TODO.json" "${SPLIT[@]}"   # match error OK -> tripo_mesh_complete
grep -q "match error (segmentation vs source): mean 0.000 mm, max 0.000 mm" "$W/last.log"
grep -q tripo_mesh_complete "$W/last.log"
"${SPLIT[@]}"
"${SPLIT[@]}" --group HEAD=1 --group BODY=0 --sweep BODY=8
"${SPLIT[@]}" --group HEAD=1 --group BODY=0 --sweep BODY=8 --single-file
python3 scripts/verify_3mf.py "$M/split/me_painted_HEAD.3mf" "$M/split/me_painted_BODY.3mf" --slots 4

echo "== Stage 4 alt: block colour (Tripo MCP -> fake Tripo)"
SEG=(python3 scripts/segment_paint_3mf.py "$M/me_textured.glb" --geometry "$M/me_geometry.3mf"
     -o "$M/seg/me_blockcolor.3mf" --palette "$PAL" --height 150 --granularity detailed
     --mixed-frac 0.95 --black-chroma 8 --color-space lab --luma-weight 0.35 --obj)
needs_tripo "$M/seg/seg_cache/me_TRIPO_TODO.json" "${SEG[@]}"
"${SEG[@]}"
python3 scripts/verify_3mf.py "$M/seg/me_blockcolor.3mf" --height 150

echo "== Stage 3 single-colour path (Tripo MCP -> fake Tripo)"
needs_tripo "$W/single/approved_TRIPO_TODO.json" python3 scripts/image_to_3d.py "$W/approved" -o "$W/single" --height 120
python3 scripts/image_to_3d.py "$W/approved" -o "$W/single" --height 120
python3 scripts/verify_3mf.py "$W/single/me.3mf" --height 120

echo
echo "SMOKE TEST PASSED  (outputs in $W)"
