#!/usr/bin/env bash
# Generate the Arria 10 internal-host PR IP or its separate clock PLL.
set -euo pipefail
if [[ $# -lt 1 || $# -gt 2 || (${2:-} != "" && ${2:-} != --family-only && ${2:-} != --clock-only) ]]; then
    echo "Usage: $0 PROJECT_DIR [--family-only|--clock-only]" >&2
    exit 2
fi
project=$1
mkdir -p "$project"
project=$(cd "$project" && pwd)
cd "$project"
target=(--part=10AX048E4F29E3SG)
if [[ ${2:-} == --clock-only ]]; then
    ip-deploy "${target[@]}" --component-name=altera_iopll \
        --output-directory="$project" --output-name=hawkeye_pr_iopll \
        --component-parameter=gui_reference_clock_frequency=125.0 \
        --component-parameter=gui_output_clock_frequency0=62.5 > pr-clock-deploy.log 2>&1
    qsys-generate hawkeye_pr_iopll.ip --synthesis=SYSTEM_VERILOG "${target[@]}" \
        --bypass-quartus-project > pr-clock-generate.log 2>&1
    test -s hawkeye_pr_iopll/hawkeye_pr_iopll.qip
    exit
fi
if [[ ${2:-} == --family-only ]]; then
    # Diagnose family visibility independently of exact-part support/licensing.
    target=('--family=Arria 10')
fi
ip-deploy "${target[@]}" --component-name=alt_pr \
    --output-directory="$project" --output-name=hawkeye_pr_ip \
    --component-parameter=PR_INTERNAL_HOST=true \
    --component-parameter=ENABLE_JTAG=false \
    --component-parameter=ENABLE_AVMM_SLAVE=true \
    --component-parameter=ENABLE_FREEZE=false \
    --component-parameter=ENABLE_INTERRUPT=false \
    --component-parameter=DATA_WIDTH_INDEX=32 \
    --component-parameter=INSTANTIATE_PR_BLOCK=true \
    --component-parameter=INSTANTIATE_CRC_BLOCK=true \
    > pr-ip-deploy.log 2>&1
qsys-generate hawkeye_pr_ip.ip --synthesis=SYSTEM_VERILOG "${target[@]}" \
    --bypass-quartus-project > pr-qsys-generate.log 2>&1
test -s hawkeye_pr_ip/hawkeye_pr_ip.qip
