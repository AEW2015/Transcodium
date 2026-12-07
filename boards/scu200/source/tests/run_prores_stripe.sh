#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
fixture="${1:-}"
lanes="${SCU200_STRIPE_LANES:-2}"
parallel_idct="${SCU200_STRIPE_PARALLEL_IDCT:-0}"
wide_input="${SCU200_STRIPE_WIDE_INPUT:-0}"
repeats="${SCU200_STRIPE_REPEATS:-1}"
[[ $lanes =~ ^[2-5]$ && $parallel_idct =~ ^[01]$ && $wide_input =~ ^[01]$ ]]
[[ $repeats =~ ^[1-9][0-9]*$ ]]
stripe_top=prores_transcode_stripe
stripe_flags=()
if (( wide_input )); then
    stripe_top=prores_transcode_stripe_wide
    stripe_flags=(-CFLAGS -DSTRIPE_WIDE_INPUT)
fi
if [[ -n $fixture ]]; then fixture=$(realpath -e -- "$fixture"); fi
out="${SCU200_STRIPE_OUT:-}"
if [[ -z $out ]]; then
    mkdir -p "$root/work"
    out=$(mktemp -d "$root/work/prores-stripe.XXXXXX")
fi
mkdir -p "$out"
cd "$out"
printf 'Streaming tests in %s\n' "$PWD"

if [[ -z $fixture ]]; then
    generated=$(mktemp -d "$PWD/generated.XXXXXX")
    ffmpeg -nostdin -v error -y -filter_threads 1 -f lavfi -i testsrc2=size=3840x2160:rate=30 \
        -frames:v 3 -pix_fmt yuv422p10le -c:v prores_ks -profile:v standard -threads 2 "$generated/uhd.mov"
    fixture="$generated/fixture"
    python3 "$root/tests/prepare_capture.py" prores "$generated/uhd.mov" "$fixture"
fi

python3 - "$fixture" <<'PY' > packets.txt
import hashlib
import json
from pathlib import Path
import sys

fixture = Path(sys.argv[1])
manifest = json.loads((fixture / "manifest.json").read_text())
source = fixture / "input.bin"
if not source.is_file():
    source = fixture / "input.icpf"
payload = source.read_bytes()
if manifest["input_codec"] != "prores" or hashlib.sha256(payload).hexdigest() != manifest["input_sha256"]:
    raise ValueError("Unexpected ProRes test playlist")
for index, picture in enumerate(manifest["access_units"]):
    start, length = picture["offset"], picture["size"]
    packet = Path(f"packet-{index:03}.icpf")
    packet.write_bytes(payload[start:start+length])
    print(packet)
PY
mapfile -t packets < packets.txt
(( ${#packets[@]} > 0 ))
scaled="$fixture/scaled.nv12"
if (( repeats > 1 )); then
    playlist=("${packets[@]}")
    for ((repeat=1; repeat<repeats; repeat++)); do packets+=("${playlist[@]}"); done
    for ((repeat=0; repeat<repeats; repeat++)); do cat "$scaled"; done > scaled.nv12
    scaled=scaled.nv12
fi

verilator --cc --exe --build -j 2 -Wno-fatal --assert --top-module "$stripe_top" "${stripe_flags[@]}" \
    --Mdir obj_stripe -GDECODER_LANES="$lanes" "-GPARALLEL_IDCT_PASSES=1'b$parallel_idct" "$root"/rtl/prores/*.sv \
    "$root"/rtl/common/{color_hd_spatial,tile_size_counter,entropy_step,tile_bytes}.sv \
    "$root/tests/prores_stripe_profile.sv" \
    "$root/tests/prores_transcode_stripe.cpp" > build.log 2>&1
timeout 120s ./obj_stripe/V"$stripe_top" stripe.obu "${packets[@]}" | tee sim.log
grep -q '^PRORES_STRIPE_REJECT_PASS ' sim.log
grep -qx "PRORES_STRIPE_PASS frames=${#packets[@]}" sim.log
[[ $(grep -c '^PRORES_STRIPE_PROFILE ' sim.log) == "${#packets[@]}" ]]
python3 "$root/tests/check_hd.py" "$scaled" stripe.obu "${#packets[@]}" \
    --spatial --spatial-exact --report verification.json

verilator --cc --exe --build -j 2 -Wno-fatal --assert --top-module prores_transcode_axi \
    --Mdir obj_ddr -GREAD_BURST_BEATS=32 -GWRITE_GATHER_LINES=16 \
    -CFLAGS -DDDR_CONTROL "$root"/rtl/{common,prores}/*.sv \
    "$root/tests/prores_transcode_stripe.cpp" > ddr-build.log 2>&1
timeout 120s ./obj_ddr/Vprores_transcode_axi ddr.obu "${packets[@]}" | tee ddr.log
grep -qx "PRORES_STRIPE_PASS frames=${#packets[@]}" ddr.log
cmp stripe.obu ddr.obu
