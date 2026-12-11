#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p work/hevc-pcm-wide
cd work/hevc-pcm-wide
run() {
  local name=$1 source=$2
  shift 2
  verilator --binary --timing -Wno-fatal "$@" --top-module hevc_pcm_wide_tb \
    --Mdir "obj-$name" ../../tests/hevc_pcm_wide_tb.sv \
    "../../rtl/hevc_encode/$source.sv" ../../rtl/avc/avc_prepared_row_cache.sv > "build-$name.log" 2>&1
  "./obj-$name/Vhevc_pcm_wide_tb"
}
run byte hevc_pcm_full_encode
run wide hevc_pcm_full_encode_wide -DWIDE
cmp byte.bin wide.bin
cp byte.bin reference.bin
run capacity hevc_pcm_full_encode_wide -DWIDE -DCAPACITY=10001
python3 - <<'PY'
from pathlib import Path
reference = Path('reference.bin').read_bytes()
limited = Path('wide.bin').read_bytes()
assert len(limited) == 10001 and limited == reference[:10001]
print('PASS full output matches and capacity abort preserves exact prefix')
PY
