#!/usr/bin/env bash
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
root=$(cd -- "$here/../../.." && pwd)
lab=$(realpath -e -- "${SCU200_LAB:?Set SCU200_LAB to the SCU200 Vivado lab directory}")
xdc=$(realpath -e -- "${SCU200_UART_XDC:-$lab/av1-encode-sim/board/uart.xdc}")
mkdir -p "$root/work" "$lab/work"
out=$(mktemp -d "$root/work/avc-pcm-uart.XXXXXX")
printf 'Build directory %s\n' "$out"
cp -- "$xdc" "$out/uart.xdc"

exec 9>"${SCU200_VIVADO_LOCK:-$lab/work/vivado-heavy.lock}"
flock -w 30 9
awk '/^MemAvailable:/ {exit !($2 >= 6 * 1024 * 1024)}' /proc/meminfo || {
    echo "Wait for at least 6 GiB of available host memory" >&2
    exit 1
}

FPGA_OUTPUT="$root" FPGA_CONTAINER_MEMORY_GIB=4 FPGA_CONTAINER_CPUS=1 FPGA_VIVADO_NO_CONTAINER_PRELOAD=1 \
    "$lab/run.sh" scu200 bash -ec '
        cd "/output/work/$1"
        timeout --kill-after=15s 240s vivado -mode batch -nojournal -notrace \
            -source /output/tests/codec-coverage/board/build.tcl -tclargs /output ./uart.xdc
        shopt -s nullglob
        files=(*.bif)
        [[ ${#files[@]} == 1 ]]
        timeout 60s bootgen -image "${files[0]}" -arch spartanup -o scu200-avc-pcm-uart.pdi
        test -s scu200-avc-pcm-uart.pdi
        sha256sum scu200-avc-pcm-uart.pdi > image.sha256
    ' bash "${out##*/}" 2>&1 | tee "$out/build.log"
grep '^SCU200_AVC_UART_BITSTREAM_PASS' "$out/build.log"
(cd "$out" && sha256sum -c image.sha256)
