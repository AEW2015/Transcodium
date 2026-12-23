#!/bin/bash
# Offline analysis of completed receipts. No device access, new encodes or builds.
set -euo pipefail
cd "$(dirname "$0")"
py="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
run_python() {
    nice -n 18 "$py" -B "$@"
}
extract_group() {
    local name=$1 expected=$2
    shift 2
    run_python extract.py --name "$name" --expect "$expected" "$@" > "$name.log"
    tail -1 "$name.log"
}
run_python fields.py
run_python verify.py
extract_group baseline 85 boardE boardF boardJ
extract_group finalists 21 boardF-mv9 boardE-live90 boardE-retest-live90 boardF-live90 boardJ-live90 boardJ-retest-live90
extract_group live30 7 boardE-live1 boardE-live2 boardE-live3 boardF-live1 boardF-live2 boardF-live3 boardJ-live1
extract_group e30 16 boardE-full
extract_group f30 16 boardF-full
extract_group f9  16 boardF-tuned-full
extract_group j30 16 boardJ-full
extract_group e90 16 boardE-retest-full
extract_group f90 16 boardF-refresh-full
extract_group j90 16 boardJ-retest-full
run_python summarize.py
run_python paired.py
