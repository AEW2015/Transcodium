#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
profile=${1:?Usage: vivado/run.sh hevc|prores wire|route [avc-selftest|prores-reread16|prores-stripe|prores-stripe3|prores-stripe-wide|prores-stripe-dual|prores-stripe-dual-dma|prores-stripe-dual-striped|prores-stripe-four]}
stage=${2:?Specify wire or route}
variant=${3:-}
jobs=${SCU200_VIVADO_JOBS:-1}
[[ $profile == hevc || $profile == prores ]]
[[ $stage == wire || $stage == route ]]
[[ $# -le 3 && ( -z $variant || $variant == avc-selftest ||
    ( $profile == prores && ( $variant == prores-reread16 || $variant == prores-stripe || $variant == prores-stripe3 ||
        $variant == prores-stripe-wide || $variant == prores-stripe-dual ||
        $variant == prores-stripe-dual-dma || $variant == prores-stripe-dual-striped ||
        $variant == prores-stripe-four ) ) ) ]]
[[ $jobs =~ ^[1-9][0-9]*$ ]]
vivado=$(realpath -e -- "${VIVADO_HOST_PATH:?Set VIVADO_HOST_PATH to Vivado 2026.2}")
board_xdc=$(realpath -e -- "${SCU200_PCIE_BOARD_XDC:?Set SCU200_PCIE_BOARD_XDC to the authorized Rev B endpoint XDC}")
suite=$(dirname -- "$vivado")
mkdir -p "$root/work"
out=$(mktemp -d "$root/work/vivado-$profile.XXXXXX")
printf 'Build directory %s\n' "$out"
license_args=()
network=none
if [[ -n ${VIVADO_LICENSE_PATH:-} ]]; then
    license=$(realpath -e -- "$VIVADO_LICENSE_PATH")
    [[ -f $license ]]
    license_args+=(--mount "type=bind,src=$license,dst=/run/vivado.lic,readonly"
        --env XILINXD_LICENSE_FILE=/run/vivado.lic)
elif [[ -n ${XILINXD_LICENSE_FILE:-} ]]; then
    license_args+=(--env XILINXD_LICENSE_FILE)
fi
if [[ ${FPGA_HOST_NETWORK:-0} == 1 ]]; then
    network=host
fi
docker run --rm --network "$network" "${license_args[@]}" --memory 12g --memory-swap 12g --cpus 4 --user 0:0 --entrypoint /bin/bash \
    --mount "type=bind,src=$root,dst=/src,readonly" \
    --mount "type=bind,src=$out,dst=/run-output" \
    --mount "type=bind,src=$suite,dst=$suite,readonly" \
    --mount "type=bind,src=$board_xdc,dst=/pcie-board.xdc,readonly" \
    --env "VIVADO_ROOT=$vivado" "${FPGA_IMAGE:-scu200-fpga:2026.2}" \
    -euc '
        # Vivado 2026.2 otherwise preloads an allocator incompatible with the
        # generated PCIe example on this container base.
        rm -f /.dockerenv
        exec setpriv --reuid "$1" --regid "$2" --clear-groups /usr/local/bin/fpga-entrypoint bash -euc "$3" bash "${@:4}"
    ' bash "$(id -u)" "$(id -g)" '
        mkdir -p /run-output/{preset,pcie,codec}
        cd /run-output/preset
        vivado -mode batch -nojournal -notrace -source /src/vivado/preset.tcl
        cd /run-output/pcie
        vivado -mode batch -nojournal -notrace -source /src/vivado/pcie/generate.tcl -tclargs "$PWD"
        vivado -mode batch -nojournal -notrace -source /src/vivado/pcie/implement.tcl -tclargs "$PWD" /pcie-board.xdc
        cd /run-output/codec
        vivado -mode batch -nojournal -notrace -source /src/vivado/full_shell.tcl -tclargs "$1" "$4" "$2" "$3"
    ' "$profile" "$stage" "$variant" "$jobs" 2>&1 | tee "$out/build.log"
