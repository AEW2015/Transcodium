#!/usr/bin/env bash
set -euo pipefail

movie=$(realpath -e -- "${1:?Supply the source video}")
out=${2:?Supply a new output directory}
target_kbps=${3:-5000}
vmaf=${VMAF_BIN:-vmaf}
[[ $target_kbps =~ ^[1-9][0-9]*$ ]]
mkdir -- "$out"
cd "$out"

ffprobe -v error -select_streams v:0 -show_entries stream=avg_frame_rate \
    -of default=noprint_wrappers=1:nokey=1 "$movie" >source-rate.txt
rate=$(< source-rate.txt)
[[ $rate =~ ^[1-9][0-9]*/[1-9][0-9]*$ ]]
ffmpeg -nostdin -v error -xerror -threads 1 -i "$movie" -map 0:v:0 -fps_mode passthrough \
    -filter_threads 1 \
    -vf scale=1920:1080:flags=lanczos+accurate_rnd:in_range=tv:out_range=tv:in_color_matrix=bt709:out_color_matrix=bt709,format=yuv420p \
    -f rawvideo reference.i420

# Use one reference picture, no B pictures, and a 100 ms VBV for low-delay controls.
buffer_kbits=$((target_kbps / 10))
(( buffer_kbits > 0 ))
for codec in h264 hevc; do
    case $codec in
        h264)
            encoder=libx264
            profile=baseline
            codec_options=(-x264-params nal-hrd=cbr:scenecut=0:sliced-threads=0:ref=1)
            ;;
        hevc)
            encoder=libx265
            profile=main
            codec_options=(-x265-params strict-cbr=1:scenecut=0:pools=none:frame-threads=1:wpp=0:ref=1)
            ;;
    esac
    ffmpeg -nostdin -v error -xerror -f rawvideo -pixel_format yuv420p -video_size 1920x1080 \
        -framerate "$rate" -i reference.i420 -an -c:v "$encoder" -profile:v "$profile" \
        -preset veryfast -tune zerolatency -g 60 -bf 0 -threads 1 \
        -b:v "${target_kbps}k" -minrate "${target_kbps}k" -maxrate "${target_kbps}k" \
        -bufsize "${buffer_kbits}k" "${codec_options[@]}" -f "$codec" "control.$codec" \
        2>"$codec-encoder.log"
    ffmpeg -nostdin -v error -xerror -threads 1 -c:v "$codec" -f "$codec" -i "control.$codec" \
        -map 0:v:0 -pix_fmt yuv420p -fps_mode passthrough -f rawvideo reconstructed.i420
    [[ $(stat -c %s reference.i420) == "$(stat -c %s reconstructed.i420)" ]]
    ffprobe -v error -f "$codec" -show_entries packet=size -show_packets -of json "control.$codec" \
        >"$codec-packets.json"
    "$vmaf" -r reference.i420 -d reconstructed.i420 -w 1920 -h 1080 -p 420 -b 8 \
        -m version=vmaf_v0.6.1 --threads 1 --json -q -o "$codec-vmaf.json"
    rm -- reconstructed.i420
done

python3 - "$rate" "$target_kbps" <<'PY'
from fractions import Fraction
import json
from math import ceil
from pathlib import Path
from statistics import fmean
import sys

rate = Fraction(sys.argv[1])
target_kbps = int(sys.argv[2])
frames, remainder = divmod(Path("reference.i420").stat().st_size, 1920 * 1080 * 3 // 2)
assert frames > 0 and remainder == 0
controls = {}
for codec in ("h264", "hevc"):
    payload_bytes = Path(f"control.{codec}").stat().st_size
    packet_sizes = [int(packet["size"]) for packet in
                    json.loads(Path(f"{codec}-packets.json").read_text())["packets"]]
    report = json.loads(Path(f"{codec}-vmaf.json").read_text())
    scores = sorted(frame["metrics"]["vmaf"] for frame in report["frames"])
    assert len(packet_sizes) == len(scores) == frames and sum(packet_sizes) == payload_bytes
    controls[codec] = {
        "bytes": payload_bytes,
        "achieved_mbps": round(float(payload_bytes * 8 * rate / frames / 1_000_000), 6),
        "largest_access_unit_bytes": max(packet_sizes),
        "mean_vmaf": round(fmean(scores), 4),
        "p05_vmaf": round(scores[ceil(frames * 0.05) - 1], 4),
        "vmaf_version": report["version"],
    }
receipt = {"frames": frames, "fps": str(rate), "target_kbps": target_kbps, "software_controls": controls}
summary = json.dumps(receipt, indent=2) + "\n"
Path("summary.json").write_text(summary)
print(summary, end="")
PY
