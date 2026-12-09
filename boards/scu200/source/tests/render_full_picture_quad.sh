#!/usr/bin/env bash
set -euo pipefail

tests=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source=$(realpath -e -- "${1:?Supply the Blackmagic source MOV}")
reference=$(realpath -e -- "${2:?Supply the aligned 1080p Lanczos I420 reference}")
h264=$(realpath -e -- "${3:?Supply the full H.264 PCM capture}")
hevc=$(realpath -e -- "${4:?Supply the full H.265 PCM capture}")
av1=$(realpath -e -- "${5:?Supply the full AV1 capture}")
out=${6:?Supply a new result directory}
font=$(realpath -e -- "${FONT_FILE:-/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf}")
frames=135
rate=30000/1001
[[ $(stat -c %s "$reference") == "$((frames * 3110400))" ]]
mkdir -- "$out"
cd "$out"
trap 'rm -f -- {h264,hevc,av1}/reconstructed.i420' EXIT

bash "$tests/score_full_picture_capture.sh" "$h264" "$reference" "$frames" h264
bash "$tests/score_full_picture_capture.sh" "$hevc" "$reference" "$frames" hevc
bash "$tests/score_full_picture_capture.sh" "$av1" "$reference" "$frames" av1
scores=$(python3 - <<'PYTHON'
from pathlib import Path
from statistics import fmean
import json

scores = {}
for codec in ('h264', 'hevc', 'av1'):
    values = [row['metrics']['vmaf'] for row in json.loads(Path(codec, 'vmaf.json').read_text())['frames']]
    scores[codec] = dict(frames=len(values), mean_vmaf=fmean(values), min_vmaf=min(values))
Path('scores.json').write_text(json.dumps(scores, indent=2) + '\n')
print(*(f"{score['mean_vmaf']:.2f}" for score in scores.values()))
PYTHON
)
read -r avc_score hevc_score av1_score <<<"$scores"

panel='scale=960:540:flags=lanczos,setsar=1,pad=960:580:0:40:color=0x151922'
label="drawtext=fontfile=$font:x=16:y=9:fontsize=24:fontcolor=white"
layout="[0:v]${panel},${label}:text='Input (Lanczos reference)'[a];"
layout+="[1:v]${panel},${label}:text='FPGA H.264 PCM  |  Mean VMAF $avc_score'[b];"
layout+="[2:v]${panel},${label}:text='FPGA H.265 PCM  |  Mean VMAF $hevc_score'[c];"
layout+="[3:v]${panel},${label}:text='FPGA AV1  |  Mean VMAF $av1_score'[d];"
layout+='[a][b][c][d]xstack=inputs=4:layout=16_16|992_16|16_612|992_612:fill=0x0e1117:shortest=1,pad=1968:1208:0:0:color=0x0e1117[v]'
raster=(-f rawvideo -pixel_format yuv420p -video_size 1920x1080 -framerate "$rate")
video=blackmagic-scu200-quad.mp4
ffmpeg -nostdin -v error -xerror "${raster[@]}" -i "$reference" \
    "${raster[@]}" -i h264/reconstructed.i420 "${raster[@]}" -i hevc/reconstructed.i420 \
    "${raster[@]}" -i av1/reconstructed.i420 -threads 1 -i "$source" \
    -filter_complex_threads 1 -filter_complex "$layout" \
    -map '[v]' -map '4:a:0?' -frames:v "$frames" -t 4.504500 \
    -c:v libx264 -preset fast -crf 16 -threads 2 -pix_fmt yuv420p -colorspace bt709 \
    -color_primaries bt709 -color_trc bt709 -color_range tv -c:a aac -b:a 256k \
    -video_track_timescale 30000 -movflags +faststart "$video"

ffprobe -v error -count_frames -show_entries stream=codec_name,codec_type,width,height,nb_read_frames,avg_frame_rate,duration \
    -of json "$video" >quad.json
python3 - <<'PYTHON'
from pathlib import Path
import json

video, audio = json.loads(Path('quad.json').read_text())['streams']
assert (video['codec_name'], video['width'], video['height']) == ('h264', 1968, 1208)
assert (video['nb_read_frames'], video['avg_frame_rate'], video['duration']) == ('135', '30000/1001', '4.504500')
assert audio['codec_name'] == 'aac' and abs(float(audio['duration']) - float(video['duration'])) < 0.022
PYTHON
ffmpeg -nostdin -v error -xerror -threads 1 -i "$video" -f null -
sha256sum "$video" >quad.sha256
