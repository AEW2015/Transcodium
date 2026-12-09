#!/usr/bin/env bash
set -euo pipefail

capture=$(realpath -e -- "${1:?Supply a full-picture AVC, HEVC or AV1 elementary stream}")
reference=$(realpath -e -- "${2:?Supply the matching 1920x1080 Lanczos I420 reference}")
frames=${3:?Supply the number of original frames scored}
out=${4:?Supply a new result directory}
[[ $frames =~ ^[1-9][0-9]*$ ]]
case "$capture" in
    *.h264) demuxer=h264; decoder=h264; codec=h264 ;;
    *.hevc|*.265) demuxer=hevc; decoder=hevc; codec=hevc ;;
    *.obu) demuxer=obu; decoder=libdav1d; codec=av1 ;;
    *) printf 'Expected a .h264, .hevc, .265 or .obu capture\n' >&2; exit 2 ;;
esac
metrics=${VMAF_BIN:-vmaf}
mkdir -- "$out"
cd "$out"

ffprobe -v error -f "$demuxer" -select_streams v:0 -count_frames \
    -show_entries stream=codec_name,width,height,nb_read_frames -of json "$capture" >stream.json
python3 - "$frames" "$codec" <<'PY'
import json
from pathlib import Path
import sys

frames = int(sys.argv[1])
codec = sys.argv[2]
stream, = json.loads(Path("stream.json").read_text())["streams"]
assert stream["codec_name"] == codec, stream
valid_heights = (1080, 1088) if codec == "av1" else (1080,)
assert stream["width"] == 1920 and stream["height"] in valid_heights, stream
assert int(stream["nb_read_frames"]) == frames, stream
PY

filters=()
if [[ $codec == av1 ]]; then filters=(-vf crop=1920:1080:0:0); fi
ffmpeg -nostdin -v error -xerror -err_detect explode -threads 1 -c:v "$decoder" -f "$demuxer" -i "$capture" \
    -map 0:v:0 "${filters[@]}" -pix_fmt yuv420p -fps_mode passthrough -f rawvideo reconstructed.i420
[[ $(wc -c <reconstructed.i420) -eq $((frames * 3110400)) ]]
[[ $(wc -c <"$reference") -ge $((frames * 3110400)) ]]
"$metrics" -r "$reference" -d reconstructed.i420 -w 1920 -h 1080 -p 420 -b 8 \
    -m version=vmaf_v0.6.1 --frame_cnt "$frames" --threads 1 --json -q -o vmaf.json
python3 - "$frames" <<'PY'
import json
from pathlib import Path
from statistics import fmean
import sys

report = json.loads(Path("vmaf.json").read_text())
scores = [frame["metrics"]["vmaf"] for frame in report["frames"]]
assert len(scores) == int(sys.argv[1]), scores
mean = fmean(scores)
print(f"Full-picture mean VMAF {mean:.4f} across {len(scores)} frames")
if mean <= 90:
    raise SystemExit("Full-picture output must score above 90 mean VMAF")
PY
