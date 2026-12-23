#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../results"
ff="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/ffmpeg"
preview(){
  test -s "$1.mp4" && test -s "$2.jpg"
  nice -n 14 "$ff" -v error -xerror -nostdin -y -threads 1 -filter_threads 1 -i "$1.mp4" -t "$3" -an -vf scale=1152:-2 -threads 1 -c:v libx264 -crf 21 -preset veryfast -movflags faststart "$2-preview.mp4"
  "$ff" -nostdin -v error -xerror -threads 1 -i "$2-preview.mp4" -progress pipe:1 -f null - |grep -Fx "frame=$((30*$3))"
}
preview pov-E pov-E-01 3
preview camera-E camera-E 10
if [[ -f piloting.mp4 ]]; then preview piloting piloting-01 5; fi
if [[ -f cameras.mp4 ]]; then preview cameras cameras 5; fi
if [[ -f stores-480.mp4 ]]; then preview stores-480 stores-480-02 10; fi
for video in sizes-EJ motion-EF interval-E; do
  if [[ -f $video.mp4 ]]; then preview "$video" "$video-01" 3; fi
done
for arch in G H K;do
  if [[ -f memory-$arch.mp4 ]];then preview memory-$arch memory-$arch-01 4;fi
done
