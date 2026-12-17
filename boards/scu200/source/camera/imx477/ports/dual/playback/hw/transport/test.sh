#!/usr/bin/env bash
# Run the host ABI tests and the PCIe/DDR path with modelled video data.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
python3 -B "$here/test_replay.py"
common=$(realpath "$here/../../../../../../../rtl/common")
build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT
verilator --binary --timing -j 2 --Mdir "$build" --top-module transport_tb \
    -Wno-PINMISSING -Wno-TIMESCALEMOD -Wno-WIDTH -Wno-UNSIGNED -Wno-CMPCONST \
    -y "$common" +libext+.sv "$here/transport_tb.sv"
"$build/Vtransport_tb"
