#!/usr/bin/env bash
# Numerical replay using the existing workspace, without access to JTAG or any media.
set -euo pipefail
cd "$(dirname "$0")/../.."
PY="${PY:-$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python}"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
"$PY" -B pilot/bench/limit.py
"$PY" -B pilot/sol/verify.py
"$PY" -B pilot/astra/evidence.py
"$PY" -B pilot/astra/verify.py pilot/records/{control,radio,extra}*-full/*/*
for run in sweep tune; do
    "$PY" -B pilot/bench/results.py "$run" "${run}F" "${run}H" --screen
done
for run in control final; do
    prefix=control
    if [[ $run == final ]];then prefix=radio;fi
    "$PY" -B pilot/bench/results.py "$run" "${prefix}F" "${prefix}H"
    "$PY" -B pilot/bench/receiver_report.py "$run"
done
"$PY" -B pilot/bench/flights.py
"$PY" -B pilot/bench/check.py
"$PY" -B pilot/bench/compare.py
"$PY" -B pilot/bench/cadence.py
"$PY" -B pilot/bench/bursts.py
"$PY" -B pilot/bench/routes.py
"$PY" -B pilot/bench/capacity.py
python3 -B pilot/bench/charts.py
python3 -B pilot/bench/radar.py
python3 -B pilot/paper/figures/functional.py
python3 -B pilot/paper/plots.py
python3 -B pilot/paper/tables.py
python3 -B pilot/bench/scaling.py
cp pilot/paper/scaling/{density,memory}.csv pilot/results/
bash pilot/paper/build.sh
python3 -B pilot/paper/publish.py
python3 -B pilot/paper/figures/usage.py
python3 -B pilot/paper/figures/proportional.py
python3 -B pilot/paper/ieee/clips.py
bash pilot/paper/ieee/build.sh
python3 -B pilot/paper/ieee/publish.py
"$PY" -B pilot/bench/book.py
"$PY" -B pilot/bench/package.py
