#!/usr/bin/env bash
# Generate only the two inputs used by the reduced Q80 camera design.
set -euo pipefail
src=$(realpath "$(dirname "$0")/../../..")
aom=$(realpath -e "${SCU200_LIBAOM_SOURCE:?Set SCU200_LIBAOM_SOURCE to libaom 3.8.2}")
build=$(realpath -e "${SCU200_LIBAOM_BUILD:?Set SCU200_LIBAOM_BUILD to the matching libaom build}")
out=$(realpath -m "${1:?Supply a new output directory}")
if [[ -e "$out" || $# -ne 1 ]]; then echo "Supply one new output directory" >&2; exit 2; fi
probe=()
if [[ -n ${SCU200_LIBAOM_PROBE_INCLUDE:-} ]]; then
    probe=(-I "$(realpath -e "$SCU200_LIBAOM_PROBE_INCLUDE")")
fi
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
"${CC:-cc}" -std=c11 -O2 -I "$aom" -I "$build" "${probe[@]}" \
    "$src/tests/prores_reference_oracle.c" "$build/libaom.a" -lm -pthread -o reference_oracle
truncate -s 3110400 source.i420
./reference_oracle 80 --fixed-tile . source.i420 64 1
python3 "$src/vivado/generate_av1_dct.py" "$aom" generated_dct.sv
sha256sum --check <<'HASHES'
8f455750457d68ee217b5afd5b652d23a63da29a4ddf42d6d98e941261668654  generated_dct.sv
d90d3bb1a9ce24c51ab3131156917f5fc890e2c31e4bef8b8e312fcf971e692e  fixed-cdfs.hex
HASHES
mkdir -p "$(dirname "$out")"
mkdir "$out"
cp generated_dct.sv fixed-cdfs.hex "$out/"
echo "SU65_ASSETS_PASS $out"
