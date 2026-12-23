#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build/rtl
for src in $(cat ../../B/sources.f); do cp "../../D/build/staged/rtl/${src##*/}" build/rtl/; done
python3 -B stage.py build/rtl
sed 's|^.*/||;s|^|rtl/|' ../../B/sources.f >build/sources.f
cp monitor.hpp plain.cpp build/
python3 -B instrument.py
mkdir -p build/plain
for source in av1_fixed_tile av1_dct_coeff_tokens av1_residual_tile av1_adaptive_tile av1_cdf_bank entropy_step tile_bytes; do cp "../../D/build/staged/rtl/$source.sv" build/plain/; done
docker run --rm --pull never --network none --memory 3g --memory-swap 3g --cpus 2 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=256m \
    --mount "type=bind,source=$PWD/build,destination=/work" \
    --entrypoint /bin/bash -w /work cpnx-rtl-cosim:26.04 -ec '
verilator --cc --exe --build -j 2 -Wno-fatal -CFLAGS "-O3 -march=native" \
    --top-module fpv_last --Mdir obj_dir -f sources.f /work/driver.cpp \
    >verilate.log 2>&1 || { tail -n 60 verilate.log; exit 1; }
verilator --cc --exe --build -j 2 -Wno-fatal -CFLAGS "-O3 -march=native" \
    --top-module av1_fixed_tile --Mdir baseline -GTILE_WIDTH=1920 \
    -GNO_FLUSH_FAST_PATH=1 -GRETIRE_NO_FLUSH_AT_COMMIT=1 -GREUSE_BASE_SIGN_RECORD=1 \
    plain/*.sv /work/plain.cpp >plain.log 2>&1 || { tail -n 60 plain.log; exit 1; }
'
