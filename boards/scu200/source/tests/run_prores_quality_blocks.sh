#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
fixture=$(realpath -e -- "${1:?Supply the packet fixture directory}")
reference=$(realpath -e -- "${2:?Supply the independent three-picture I420 reference}")
libaom_source=$(realpath -e -- "${SCU200_LIBAOM_SOURCE:?Supply the pinned libaom source directory}")
libaom_build=$(realpath -e -- "${SCU200_LIBAOM_BUILD:?Supply the matching libaom build directory}")
mkdir -p "$root/work"
out=${SCU200_PRORES_QUALITY_OUT:-$(mktemp -d "$root/work/prores-quality-blocks.XXXXXX")}
mkdir -p "$out/oracle"
out=$(realpath -e -- "$out")
include_probe=()
if [[ -n ${SCU200_LIBAOM_PROBE_INCLUDE:-} ]]; then
    include_probe+=(-I "$SCU200_LIBAOM_PROBE_INCLUDE")
fi
${CC:-cc} -std=c11 -O2 -Wall -Wextra -Werror -I "$libaom_source" -I "$libaom_build" "${include_probe[@]}" \
    "$root/tests/prores_reference_oracle.c" "$libaom_build/libaom.a" -lm -pthread -o "$out/reference_oracle"
"$out/reference_oracle" 96 "$out/oracle" "$reference" | tee "$out/oracle.log"
SCU200_LIBAOM_SOURCE="$libaom_source" SCU200_PRORES_QUALITY_ORACLE="$out/oracle" \
    SCU200_PRORES_QUALITY_OUT="$out" bash "$root/tests/run_prores_quality_frontend.sh" "$fixture"
cmp "$reference" "$out/scaled.i420"
for plane in 0 1 2; do
    cmp "$out/levels-$plane.txt" "$out/oracle/expected-levels-$plane.txt"
    cmp "$out/recon-$plane.bin" "$out/oracle/expected-recon-$plane.bin"
done
echo PRORES_AV1_RESIDUAL_PIPELINE_PASS
