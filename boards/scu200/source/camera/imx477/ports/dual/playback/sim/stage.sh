#!/usr/bin/env bash
# Materialize only the files consumed by the simulator and OOC synthesis.
# The newer optional adaptive paths differ even with ADAPTIVE=0.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
dest=$(realpath -m "${1:?supply a new staging directory}")
[[ ! -e "$dest" ]] || { echo "Stage already exists" >&2; exit 2; }
cd "$here"
rev=d2916f451d528c15b83f88eb6c850119ab018211
python3 -B ../../stage.py scu200 "$dest" --detail
for file in av2_ac_symbols.sv av2_range.sv av2_stream.sv av2_syntax.sv; do
    git show "$rev:codecs/av2/rtl/$file" > "$dest/rtl/$file"
done
cd "$dest"
grep -E '  \./(rtl/.*[.]sv|camera/rtl/imx477_av1_source[.]sv|platform/stream_pair[.]sv)$' \
    "$here/../../detail/scu200/source.sha256" > source.sha256
sha256sum --quiet -c source.sha256
# Keep the optional entropy adaptation modules out of the default fileset.
mkdir adaptive
for module in ac_symbols adaptive adaptive_tables range stream syntax; do
    git -C "$here" show "c3f51eaafb7cdce3fdfdc12c7da4ceab0350297c:codecs/av2/rtl/av2_$module.sv" > "adaptive/av2_$module.sv"
done
grep -E '  \./rtl/av2_(ac_symbols|adaptive|adaptive_tables|range|stream|syntax)[.]sv$' \
    "$here/../../adaptive/scu200/source.sha256" | sed 's@\./rtl/@./adaptive/@' | sha256sum --quiet -c -
echo "STAGED $dest"
