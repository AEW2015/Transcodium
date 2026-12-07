#!/usr/bin/env bash
# SPDX-License-Identifier: 0BSD
set -euo pipefail

if (( $# < 4 )); then
    echo "usage: $0 LIBAOM_STATIC SPEC_HTML INPUT_1080P_YUV420P OUTPUT_DIRECTORY [model options]" >&2
    exit 2
fi

board_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
archive=$1
spec_html=$2
input=$3
output=$4
shift 4

mkdir -p -- "$output"
cc -O2 -Wall -Wextra -Werror -fPIC -shared -Wl,-z,defs \
    "$board_dir/quality_intra_transform.c" "$archive" -lm -lpthread \
    -o "$output/aom_transform.so"
PYTHONDONTWRITEBYTECODE=1 python3 "$board_dir/quality_intra.py" --spec-html "$spec_html" \
    --transform "$output/aom_transform.so" "$input" "$output" "$@" | tee "$output/frames.jsonl"

for decoder in libaom-av1 libdav1d; do
    ffmpeg -nostdin -hide_banner -v error -xerror -y -f obu -c:v "$decoder" -i "$output/model.obu" \
        -an -pix_fmt yuv420p -f rawvideo "$output/$decoder.yuv"
    cmp -- "$output/model.yuv" "$output/$decoder.yuv"
    echo "$decoder reconstruction matches the model"
done
