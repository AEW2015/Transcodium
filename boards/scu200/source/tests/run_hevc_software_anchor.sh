#!/usr/bin/env bash
set -euo pipefail
source_raster=$(realpath -e -- "${1:?Supply the 1920x1080 box-scaled I420 source}")
quality_reference=$(realpath -e -- "${2:?Supply the aligned Lanczos I420 reference}")
out=${3:?Supply a new result directory}
frames=${4:-120}
[[ $frames =~ ^[1-9][0-9]*$ ]]
bytes_per_frame=3110400
(( $(wc -c <"$source_raster") >= frames * bytes_per_frame ))
(( $(wc -c <"$quality_reference") >= frames * bytes_per_frame ))
mkdir -- "$out"
cd "$out"
ffmpeg -version >ffmpeg-version.txt

raw=(-f rawvideo -pixel_format yuv420p -video_size 1920x1080 -framerate 30)
for mode in intra low-delay; do
    gop=1
    references=1
    if [[ $mode == low-delay ]]; then gop=60; fi
    ffmpeg -nostdin -hide_banner -v warning "${raw[@]}" -i "$source_raster" -frames:v "$frames" \
        -c:v libx265 -profile:v main -preset fast -tune zerolatency -b:v 5M -maxrate 5M -bufsize 5M \
        -x265-params "pools=1:frame-threads=1:bframes=0:rc-lookahead=0:scenecut=0:repeat-headers=1:keyint=$gop:ref=$references:strict-cbr=1:hrd=1" \
        -f hevc "$mode.hevc" >"$mode.encode.log" 2>&1
    ffmpeg -nostdin -v error -xerror -err_detect explode -threads 1 -f hevc -i "$mode.hevc" \
        -pix_fmt yuv420p -fps_mode passthrough -f rawvideo "$mode.i420"
    (( $(wc -c <"$mode.i420") == frames * bytes_per_frame ))
    for metric in psnr ssim; do
        ffmpeg -nostdin -hide_banner -filter_complex_threads 1 \
            "${raw[@]}" -i "$mode.i420" "${raw[@]}" -i "$quality_reference" \
            -lavfi "$metric=shortest=1" -frames:v "$frames" -f null - >"$mode.$metric.log" 2>&1
    done
    if [[ -n ${VMAF_BIN:-} ]]; then
        "$VMAF_BIN" -r "$quality_reference" -d "$mode.i420" -w 1920 -h 1080 -p 420 -b 8 \
            -m version=vmaf_v0.6.1 --frame_cnt "$frames" --threads 1 --json -q -o "$mode.vmaf.json"
    fi
    awk -v mode="$mode" -v bytes="$(wc -c <"$mode.hevc")" -v frames="$frames" \
        'BEGIN {printf "%s frames=%d bytes=%d actual_mbps=%.3f\n", mode, frames, bytes, bytes*8*30/frames/1e6}'
    grep -E 'PSNR y:|SSIM Y:' "$mode."{psnr,ssim}.log
done
