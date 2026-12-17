set -euo pipefail
verilator --version
verilator --cc --exe --build -O3 -j 3 -Wno-fatal -DCAM8_SKIP_BLANKING \
    -CFLAGS '-O3 -march=native -DNDEBUG' -MAKEFLAGS 'OPT_FAST=-O3' \
    --Mdir "$PWD/obj_dir" --top-module bench "$PWD"/probe/rtl/*.sv \
    "$PWD"/probe/camera/rtl/imx477_av1_source.sv "$PWD"/probe/platform/stream_pair.sv \
    "$PWD"/rtl/*.sv "$PWD/bench/bench.sv" "$PWD/bench/drive.cpp" -o "$PWD/sim" >build.log 2>&1 || {
    tail -15 build.log; exit 1; }
sha256sum sim drone.json > drone.sha256
