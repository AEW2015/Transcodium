#!/bin/bash
# Offline only. Requires both completed board sessions and the original input suite.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
mkdir -p duel/logs duel/results
if [[ -f duel/results/removed-current.csv ]];then
    echo "Footage retired. Rebuilding from verified measurement records."
    "$PY" -B duel/report.py
    python3 -B duel/figures.py
    exit 0
fi
groups=(duel{F,H}-{sol,terra,control}-full duelF-sol-live90 duelH-terra-live90)
date -u
"$PY" -B duel/scorecard.py verify -j 2 >duel/logs/verify.log 2>&1 &
checks=$!
"$PY" -B duel/scorecard.py score -j 8 >duel/logs/score.log 2>&1 &
scores=$!
problem=0
wait "$checks" || problem=1
tail -n 3 duel/logs/verify.log
wait "$scores" || problem=1
tail -n 3 duel/logs/score.log
((problem == 0)) || exit 1
date -u
python3 -B E/bench/protocol.py "${groups[@]}" >duel/results/protocol.json
"$PY" -B duel/scorecard.py tasks -j 6 >duel/logs/tasks.log 2>&1 || problem=1
tail -n 3 duel/logs/tasks.log
((problem == 0)) || exit 1
"$PY" -B duel/report.py |tee duel/logs/report.log
python3 -B duel/figures.py
date -u
