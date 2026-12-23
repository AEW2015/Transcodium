#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -B board.py
map_z="${MAP_Z:-$HOME/Transcodium-Lattice-AV1-AV2/loadouts/lattice-av1-av2/bench/certuspro/pcie_av1/build/av1-prototypes/quad/ladder/map-z}"
mkdir -p build/ip
ln -sfn "$map_z/ip/pcie_ep/rtl/pcie_ep.sv" build/ip/pcie_ep.sv
ln -sfn "$map_z/pll_250.sv" build/ip/pll_250.sv
build/staged/fpga/build.sh map --ip-dir "$PWD/build/ip" --out "$PWD/build/${1:-map}" --docker lattice-radiant-2026.1:latest --license-file "$HOME/lattice/lic.dat"
