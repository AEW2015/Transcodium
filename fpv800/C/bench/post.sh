#!/bin/bash
# Offline scoring, after the live session and the original image are verified.
set -euo pipefail
cd "$(dirname "$0")/../.."
py=${PY:-$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python}
groups=(boardC boardC-live{1..6} boardC-extended boardC-endurance boardC-full confirmC-ram{1..3})
test -s evidence/restore-C.log
test -s evidence/restore-ramC.log
grep -q '^Restored .*r7s8$' evidence/hw-C.log
test "$(find evidence/boardC* -name encode.json | wc -l)" -eq 207
export OPENBLAS_NUM_THREADS=1 OMP_THREAD_LIMIT=1
# No live scoring during replay. The second pass uses both independent decoders
# on the complete padded picture, before any crop or conversion.
"$py" -B C/verify/check_last.py "${groups[@]}" -j 3 --expect 210 >C/results/last.json 2>C/build/check-last.err &
check=$!
"$py" -B C/bench/videos.py comparison pilot >C/build/video.log 2>&1 &
video=$!
WORKERS=6 "$py" -B C/bench/evaluate.py --all >C/build/scores.log 2>&1 &
score=$!
rc=0
wait "$check" || rc=1
wait "$video" || rc=1
wait "$score" || rc=1
((rc==0)) || { tail -c 720 C/build/scores.log; tail -c 500 C/results/last.json; tail -c 640 C/build/video.log; exit 1; }
"$py" -B C/bench/videos.py live inline >>C/build/video.log 2>&1 &
video=$!
python3 -B review/protocol.py sim alt extended board confirm "${groups[@]}" >C/results/checks.json
"$py" -B C/bench/analyze.py | tee C/build/summary.log
python3 -B C/bench/plot.py
wait "$video"
cat C/build/video.log
