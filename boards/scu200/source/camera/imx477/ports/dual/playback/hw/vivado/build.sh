#!/usr/bin/env bash
# Run inside a staged directory with the Vivado 2026.2 environment.
# No hardware access. A failed timing check blocks export of codec_shell.pdi.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$root"
stage=${1:-wire}
jobs=${2:-2}
if [[ $# -gt 2 || ! $stage =~ ^(wire|route)$ || ! $jobs =~ ^[1-9][0-9]*$ ]]; then
    echo "Usage: bash vivado/build.sh wire|route [jobs]" >&2
    exit 2
fi
sha256sum --quiet -c source.sha256
vivado -version > version.log
grep -Eq '[Vv]ivado v2026\.2([^0-9]|$)' version.log || { cat version.log >&2; exit 1; }
export SCU200_PCIE_GEN=3
unset SCU200_IMX477_SOURCE SCU200_AV1_CAMERA_MODE SCU200_INCREMENTAL_DCP
v="$root/vivado"
work="$root/$stage"
mkdir "$work"
mkdir "$work"/{preset,pcie,codec}
run_vivado() {
    local name=$1
    shift
    vivado -mode batch -nojournal -notrace -log "$name.log" -source "$@" | tee "$name-launcher.log"
}
cd "$work/preset"
run_vivado preset "$v/preset.tcl"
cd "$work/pcie"
run_vivado generate "$v/pcie/generate.tcl" -tclargs "$PWD"
run_vivado implement "$v/pcie/implement.tcl" -tclargs "$PWD" "$v/pcie-only.xdc"
cd "$work/codec"
run_vivado full "$v/full_shell.tcl" -tclargs prores "$jobs" "$stage" cam8-yuy8
grep -q '^YUY8_BD_PASS' full-launcher.log
(cd "$root" && sha256sum --quiet -c source.sha256)
if [[ $stage == wire ]]; then
    grep -q '^SCU200_WIRING_PASS' full-launcher.log
else
    grep -q '^YUY8_ROUTED_BACKEND_PASS' full-launcher.log
    grep -q '^PLATFORM_CODEC_SHELL_BUILD_PASS' full-launcher.log
    sha256sum codec_shell.pdi > codec_shell.sha256
fi
echo "YUY8_BUILD_PASS $stage $PWD"
