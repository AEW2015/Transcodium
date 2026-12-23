#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
tester="$HOME/lattice/examples/certuspro-nx-pcie/lpddr4_tester"
mkdir -p build/industrial/lpddr4_mc
docker run --rm --pull never --network none --cpus 2 --memory 2g --memory-swap 2g --cap-drop ALL   --user "$(id -u):$(id -g)" --entrypoint /bin/bash --env HOME=/tmp   --env FOUNDRY=/opt/lattice/radiant/2026.1/ispfpga   -v "$tester:/tester:ro" -v "$PWD/build/industrial:/job" -w /job lattice-radiant-2026.1:latest -ec '
  "$FOUNDRY/bin/lin64/ipgen" -o /job/lpddr4_mc -proj_dir /job   -ip /tester/vendor_ip/latticesemi.com_memory_controller_2.5.0   -cfg /tester/lpddr4_mc_533mhz_ref.cfg.json -name lpddr4_mc -platform Radiant   -a LFCPNX -f LFCPNX -p LFCPNX-100 -t LFG672 -sp 9_High-Performance_1.0V -op Industrial'
test -s build/industrial/lpddr4_mc/rtl/lpddr4_mc.sv
