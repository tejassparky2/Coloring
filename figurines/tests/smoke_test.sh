#!/usr/bin/env bash
# Offline smoke test of Stages 3-6 - no API keys, no credits.
#
#   bash tests/smoke_test.sh            (run from figurines/)
#
# Builds a synthetic figure, serves it from a FAKE Tripo v3 API on localhost,
# and runs: gen_textured_for_color -> colorize (plain + tuned) -> render ->
# verify -> colorgroup_to_painted -> split pass 1 + pass 2 (separate files and
# --single-file) -> segment_paint -> verify.  Also checks that an empty-<build>
# file is rejected by verify_3mf.py and render_3mf.py.
#
# It tests the scripts' plumbing and geometry code against Tripo's documented
# interface. It does NOT test Tripo or fal.ai themselves.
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
export TRIPO_API_BASE="http://127.0.0.1:$PORT/v3" TRIPO_API_KEY=fake

M="$W/models"; mkdir -p "$W/approved"
python3 -c "from PIL import Image; Image.new('RGB',(64,64),'white').save('$W/approved/me.png')"
PAL="#2C8B85,#E2B088,#16120F,#F0ECE2,#D8A028"

echo "== Stage 3 (fake Tripo)"
python3 scripts/gen_textured_for_color.py "$W/approved/me.png" "$M"
python3 scripts/gen_textured_for_color.py "$W/approved/me.png" "$M" | grep -q "skipping"   # idempotent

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

echo "== Stage 6 (fake Tripo)"
if python3 scripts/split_painted_3mf.py "$M/me_colored.3mf" -o "$M/split" 2>/dev/null; then
  echo "splitter accepted a bare 3MF!"; exit 1; fi
python3 scripts/colorgroup_to_painted.py "$M/me_colored.3mf" -o "$M/me_painted.3mf"
python3 scripts/verify_3mf.py "$M/me_painted.3mf"
python3 scripts/split_painted_3mf.py "$M/me_painted.3mf" -o "$M/split" --slots 4
python3 scripts/split_painted_3mf.py "$M/me_painted.3mf" -o "$M/split" --slots 4 \
  --group HEAD=1 --group BODY=0 --sweep BODY=8
python3 scripts/split_painted_3mf.py "$M/me_painted.3mf" -o "$M/split" --slots 4 \
  --group HEAD=1 --group BODY=0 --sweep BODY=8 --single-file
python3 scripts/verify_3mf.py "$M/split/me_painted_HEAD.3mf" "$M/split/me_painted_BODY.3mf" --slots 4

echo "== Stage 4 alt: block colour (fake Tripo)"
python3 scripts/segment_paint_3mf.py "$M/me_textured.glb" --geometry "$M/me_geometry.3mf" \
  -o "$M/seg/me_blockcolor.3mf" --palette "$PAL" --height 150 --granularity detailed \
  --mixed-frac 0.95 --black-chroma 8 --color-space lab --luma-weight 0.35 --obj
python3 scripts/verify_3mf.py "$M/seg/me_blockcolor.3mf" --height 150

echo
echo "SMOKE TEST PASSED  (outputs in $W)"
