#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
ff=${FFMPEG:-$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/ffmpeg}
w=${1:-640}; h=${2:-360}; n=${3:-3}; q=${4:-160}
cw=$(( (w+63)/64*64 )); ch=$(( (h+63)/64*64 ))
p=build/test-${h}-${q}
"$ff" -hide_banner -loglevel error -y -threads 1 -filter_threads 1 -f rawvideo -pix_fmt yuv420p -s 1920x1080 -r 30 -i "$HOME/Videos/certuspro-suite/unique/raw/01.i420" -vf "scale=$w:$h:flags=lanczos" -frames:v "$n" -threads 1 -f rawvideo "$p.i420"
time B_RECON=$p.recon python3 -B encode.py "$p.i420" "$w" "$h" 30 "$p" --q "$q"
cat "$p.csv"
for codec in libdav1d libaom-av1; do
    "$ff" -hide_banner -loglevel error -y -xerror -err_detect explode -threads 1 -c:v "$codec" -f obu -i "$p.obu" -filter_threads 1 -vf "crop=$cw:$ch:0:0,settb=1/30,setpts=N" -fps_mode passthrough -enc_time_base filter -pix_fmt yuv420p -threads 1 -f rawvideo "$p.$codec"
    cmp "$p.$codec" "$p.recon"
    echo "$w x $h $codec bit-exact"
done
