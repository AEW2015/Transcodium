#!/usr/bin/env bash
# SPDX-License-Identifier: 0BSD
set -euo pipefail

if (( $# < 2 || $# > 3 )); then
    echo "usage: $0 HOLDOUT_DIRECTORY OUTPUT_DIRECTORY [VMAF_CLI]" >&2
    exit 2
fi

board_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
references=$1
output=$2
vmaf=${3:-vmaf}
mkdir -p -- "$output"
cc -O3 -std=c11 -Wall -Wextra -Werror "$board_dir/quality_ideal_dct.c" -lm -o "$output/ideal_dct"

for scene in Boat FoodMarket; do
    reference="$references/$scene/post-prores-reference.yuv"
    for shape in 32:8 32:16 16:8; do
        block=${shape%:*}
        keep=${shape#*:}
        name="$output/$scene-${block}x$keep"
        "$output/ideal_dct" "$reference" "$name.yuv" "$block" "$keep"
        "$vmaf" --quiet --reference "$reference" --distorted "$name.yuv" \
            --width 1920 --height 1080 --pixel_format 420 --bitdepth 8 \
            --model version=vmaf_v0.6.1neg --json --output "$name.json"
    done
done
