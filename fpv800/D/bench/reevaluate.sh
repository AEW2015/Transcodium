#!/bin/bash
# Run only offline after the board has been restored.
set -euo pipefail
cd "$(dirname "$0")/../.."
py=${PY:-$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python}
arch=${1:?use C or D}
case "$arch" in
C) stem=confirmC-fast ;;
D) stem=boardD ;;
*) exit 2 ;;
esac
test -s "evidence/restore-paired$arch.log"
grep -q '^Restored .*r7s8$' "evidence/hw-paired$arch.log"
groups=("$stem" "$stem-extended" "$stem-live1" "$stem-live2" "$stem-live3")
export OMP_THREAD_LIMIT=1 OPENBLAS_NUM_THREADS=1
"$py" -B "$arch/verify/check_last.py" "${groups[@]}" -j 2 --expect 69 > "C/results/paired-$arch-last.json" &
check=$!
"$py" -B D/bench/paired_score.py "$arch" > "D/build/post-$arch.log" 2>&1 &
score=$!
wait "$check"
wait "$score"
python3 -B review/protocol.py "${groups[@]}" >"C/results/paired-$arch-protocol.json"
echo "PASS $arch transport trials"
