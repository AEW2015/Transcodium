#!/usr/bin/env bash
# Reuse the exact same input and paired controls as sweep.sh and trick.sh.
set -euo pipefail
export here=$(dirname "$(realpath "$0")")
export build=$(realpath "$1") inputs=$(realpath "$2") controls=$(realpath "$3")
export out=$(realpath "$4") prior=$(realpath "$5")
printf '%s\n' rockies-fast coast-fast town freestyle-peak rockies-slow coast-slow |
xargs -r -P "${JOBS:-2}" -n1 bash -ec '
    if [[ $1 == freestyle-peak ]]; then inputs="$prior/inputs"; controls="$prior/control"; fi
    log="$out/$1-balanced.log"
    python3 -B "$here/run.py" "$build" "$inputs" "$controls" "$out" "$1" balanced 8 > "$log" 2>&1 || { tail -15 "$log"; exit 255; }
    tail -1 "$log"
' run
