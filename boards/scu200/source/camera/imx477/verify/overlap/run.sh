#!/bin/bash
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
rtl=${SCU200_RTL_ROOT:-"$here/../../../../rtl/common"}
tool_root=${SCU200_IVERILOG_ROOT:-}
work=$(mktemp -d /tmp/scu200-overlap-check.XXXXXX)
trap 'rm -rf "$work"' EXIT
if [[ -n $tool_root && -x "$tool_root/bin/iverilog" ]]; then
    lib=$tool_root/lib/x86_64-linux-gnu/ivl
    compile=("$tool_root/bin/iverilog" -B "$lib")
    simulate=("$tool_root/bin/vvp" -M "$lib")
else
    compile=(iverilog)
    simulate=(vvp)
fi

simulate_test() {
    local top=$1
    shift
    "${compile[@]}" -g2012 -s "$top" -o "$work/$top" "$@"
    "${simulate[@]}" "$work/$top"
}

simulate_test av1_overlap_footer_tb "$rtl/av1_overlap_footer.sv" "$here/av1_overlap_footer_tb.sv"
simulate_test av1_raw_lease_tb "$rtl/av1_dual_source_capture.sv" "$here/av1_raw_lease_tb.sv"
simulate_test i420_source_dma_reader_tb "$rtl/i420_source_dma_reader.sv" "$here/i420_source_dma_reader_tb.sv"
simulate_test tb "$here/cam5_requester_tb.sv" "$rtl/cam5_overlap_control.sv" \
    "$rtl/i420_source_dma_reader.sv" "$rtl/queued_packet_requester.sv" \
    "$rtl/pcie_packet_dma_rx128.sv" "$rtl/packet_dma_read_rc.sv"
