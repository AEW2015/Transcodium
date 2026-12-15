#!/usr/bin/env bash
# Small offline checks. No generated assets, camera or vendor tools required.
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
if [[ $# -gt 1 || ($# -eq 1 && $1 != --strip) ]]; then
    echo "Usage: bash run.sh [--strip]" >&2
    exit 2
fi
rtl="$here/../rtl"
camera="$here/../camera/rtl"
root=${SCU200_IVERILOG_ROOT:-}
if [[ -n $root ]]; then
    root=$(realpath -e "$root")
    lib="$root/lib/x86_64-linux-gnu/ivl"
    compile=("$root/bin/iverilog" -B "$lib")
    simulate=("$root/bin/vvp" -M "$lib")
else
    compile=(iverilog)
    simulate=(vvp)
fi
work=$(mktemp -d "$(realpath "${TMPDIR:-/tmp}")/su45-tests.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
cd "$work"
python3 -B "$here/test_pack.py"
python3 -B "$here/vectors.py"
"${compile[@]}" -g2012 -s policy_tb -o policy.vvp "$rtl/policy.sv" "$here/policy_tb.sv"
"${simulate[@]}" policy.vvp
"${compile[@]}" -g2012 -s cutoff_tb -o cutoff.vvp "$rtl/block_cutoff.sv" "$here/cutoff_tb.sv"
"${simulate[@]}" cutoff.vvp "+cycles=$(wc -l < cycles.txt)"
for words in 4 45056; do
    "${compile[@]}" -g2012 -s store_tb -Pstore_tb.WORDS="$words" \
        -Pstore_tb.EXPECTED="$(wc -l < memory.hex)" -o store.vvp "$rtl/anchor_store.sv" "$here/store_tb.sv"
    "${simulate[@]}" store.vvp
done
"${compile[@]}" -g2012 -s ingress_tb -o ingress.vvp "$here/../../../rtl/imx477_av1_source.sv" \
    "$camera/imx477_stream_ingress.sv" "$here/../../su65/stream/camera/ingress_tb.sv"
"${simulate[@]}" ingress.vvp
if [[ ${1:-} == --strip ]]; then
    "${compile[@]}" -g2012 -s strip_tb -o strip.vvp "$rtl/strip_store.sv" "$here/strip_tb.sv"
    "${simulate[@]}" strip.vvp "+seed=${STRIP_SEED:-454771}"
fi
echo SU45_TESTS_PASS
